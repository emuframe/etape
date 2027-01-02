# ETAPE y z/OS: interfaces, compatibilidad y soporte

Para programadores de sistemas z/OS y para quien revise ETAPE desde IOS o
DFSMS.  Cuenta que usa ETAPE de z/OS, por que entra en la E/S por la
entrada de STARTIO, con que salvaguardas, y que se puede esperar de IBM y
de ETAPE.  Version del producto: 0.1.10, beta publica.
English: `ETAPE_ZOS_INTERFACES.en.md`.

Reglas de este documento:

- Las citas son solo de publicaciones de IBM: titulo, numero de
  publicacion y capitulo o pagina.  Las citas en ingles son literales.
- "Medido" quiere decir medido en z/OS, en el sistema de pruebas del
  proyecto, y se dice que se hizo.  No se ha medido todavia en un servidor
  IBM Z de produccion.
- Lo que no esta probado se dice.

## Resumen

- ETAPE presenta a z/OS unidades de cinta IBM 3480, 3490E y 3590 que no
  tienen hardware detras.  Para servirlas tiene que ver toda E/S dirigida a
  ellas, la pida quien la pida.
- La unica entrada comun de esa E/S es la de STARTIO: la palabra IOCSSCQ
  del area IOCOM.  IBM documenta esa palabra, pero no como interfaz de
  programacion.  ETAPE la usa sabiendolo.
- Todo lo demas que ETAPE usa de z/OS es interfaz documentada (salidas
  OCE, DFSMSrmm, OAM, TCP/IP, servicios autorizados), salvo una lista
  corta y conocida de campos y macros de IOS (seccion 1.2).
- ETAPE solo se activa en z/OS 3.1 y 3.2, solo si la palabra tiene la
  direccion de IBM, y la cambia de forma atomica.  Al desactivarse la
  devuelve a IBM sin IPL.
- ETAPE no es un producto de IBM y no tiene soporte de IBM (seccion 4).

## 1. Lo que ETAPE usa de z/OS

La lista sale de los fuentes del build: de ellos genera el proyecto un
inventario, campo a campo, que no se publica.

### 1.1 Interfaces de programacion documentadas

| Interfaz | Para que la usa ETAPE | Publicacion de IBM |
|---|---|---|
| Salidas OCE dinamicas `OCE_VOLUMEMOUNT`, `OCE_FILESTART` y `OCE_FILEEND` (el modulo `IFG019VM` de ETAPE) y su lista de parametros `IFGTEP` | Verificar cada montaje y recoger, en cada OPEN y CLOSE de cinta, el trabajo, el paso, el DSN y el fichero | z/OS DFSMS Installation Exits, SC23-6850-60, cap. 3, "Open, Close, End-of-Volume Tape Management Exits", p. 76 |
| `SETPROG EXIT` y `D PROG,EXIT` (operador); `CSVDYNEX REQUEST=LIST` | Poner `IFG019VM` en las tres salidas y comprobar, en el ACTIVATE y cada 10 segundos, que es el unico modulo activo | z/OS MVS System Commands, SA38-0666-60, cap. 4; Authorized Assembler Services Reference ALE-DYN, SA23-1372-60, cap. 38 |
| Salida `EDG_EXIT200` de DFSMSrmm (el modulo `ETAPUX20`) y su lista `EDGPL200` | Saber que volumenes devuelve RMM a scratch | z/OS DFSMSrmm Implementation and Customization Guide, SC23-6874-60, cap. 11 y apendice A |
| `EDGXCI` | Consultar y cambiar en RMM los volumenes que el servidor de cintas retiene | z/OS DFSMSrmm Application Programming Interface, SC23-6872-60, cap. 1 |
| `CBRXLCS` (mapas `CBRLCSPL` y `CBRTVI`) | Consultar en OAM un volumen de una libreria | z/OS DFSMS OAM Planning, Installation, and Storage Administration Guide for Tape Libraries, SC23-6867-60, cap. 6, p. 185 |
| `EZASMI` | La conexion TCP/IP con el servidor de cintas | z/OS Communications Server: IP Sockets Application Programming Interface Guide and Reference, SC27-3660-60, cap. 12, p. 193 |
| `IEEVARYD` (mapas `IEEZB833` e `IEEZB834`) | Poner ONLINE sus unidades en el ACTIVATE y OFFLINE en el DEACTIVATE | z/OS MVS Programming: Authorized Assembler Services Reference EDT-IXG, SA23-1373-60, cap. 88, p. 859 |
| `UCBLOOK`, `UCBPIN`, `UCBSCAN`, `UCBINFO` | Hallar, fijar y leer la UCB de cada unidad | Authorized Assembler Services Reference SET-WTO, SA23-1375-60, caps. 26 a 29 |
| `IOSCMXR` | La extension comun de la UCB (el contador de sense; `UCBASID`, el espacio que tiene la unidad, para nombrar su trabajo en los mensajes) | SA23-1373-60, cap. 105 |
| `NUCLKUP` | Comprobar, antes de cambiar nada, que IOCSSCQ tiene la direccion de la rutina IOSVSSCQ de IBM | Authorized Assembler Services Reference LLA-SDU, SA23-1374-60, cap. 16, p. 131 |
| `DATOFF INDCDS` | Cambiar la palabra IOCSSCQ de forma atomica | SA23-1372-60, cap. 43, p. 509 |
| `RESMGR`, `ESTAEX`, `SETFRR`, `CALLRTM` | Recuperacion: acabar las E/S de un trabajo o de la STC que terminan | SA23-1374-60, cap. 34; SA23-1373-60, cap. 6; SA23-1375-60, cap. 2; SA23-1372-60, cap. 17 |
| `IEAMSCHD`, `SUSPEND`, `RESUME`, `SETLOCK`, `LOCASCB`, `ALESERV` | Programar SRB, suspenderlos y reanudarlos, serializar | SA23-1373-60, cap. 45; SA23-1375-60, caps. 3 y 15; SA23-1374-60, caps. 5, 35 y 36; SA23-1372-60, cap. 2 |
| `IEANTCR`, `IEANTRT` | Pares name/token de sistema que anclan las tablas de ETAPE (ETAPE no usa CVTUSER) | SA23-1373-60, caps. 47 y 49 |
| `IARV64 REQUEST=GETCOMMON` | Almacenamiento comun por encima de la barra | SA23-1373-60, cap. 35 |
| `IAZXJSAB`, `EXTRACT` | El JOBID, el usuario y el paso de un trabajo, para la auditoria | SA23-1373-60, caps. 38 y 13 |
| `MGCRE` | La salida de RMM pasa a la STC la orden de un volumen devuelto a scratch | SA23-1374-60, cap. 11 |
| `SYSEVENT TRANSWAP` | Hacer no intercambiable la STC | SA23-1375-60, cap. 20 |
| `CSRSI` (mapa `CSRSIIDF`), por la rutina de enlace de `SYS1.CSSLIB` | El tipo de maquina: por defecto la beta solo se activa en el tipo 1090 (`EMULATOR=NO` en ETAPECFG quita la puerta, sin soporte en la beta) | Authorized Assembler Services Reference ALE-DYN, SA23-1372-60, cap. 34, pp. 279-282; z/OS MVS Data Areas Vol 1, GA32-0935-60, "CSRSIIDF programming interface information" |
| Campos de interfaz: `ECVTPSEQ` (ECVT), `CVTIXAVL` (CVT), los de interfaz de la UCB (`UCBCHAN`, `UCBTBYT3`, `UCBTBYT4`, `UCBALOC`, `UCBONLI` y otros), del SRB, del TCB, del ASCB y del JSAB | La version de z/OS, llegar al IOCOM, identificar sus unidades | z/OS MVS Data Areas, vols. 1 a 4, GA32-0935-60 a GA32-0938-60: la seccion "programming interface information" de cada area |
| Servicios corrientes (`GETMAIN`, `FREEMAIN`, `WTO`, `STIMER`, `STIMERM`, `WAIT`, `POST`) | Lo de cualquier programa | z/OS MVS Programming: Assembler Services Reference, SA23-1369-60 y SA23-1370-60 |

Las unidades son de tipos estandar de IBM, definidas en HCD con una
unidad de control `NOCHECK` que da a cada una un subcanal real.  ETAPE no
usa una UIM propia ni un tipo de unidad propio (ver 2.4).

### 1.2 Lo que no es interfaz de programacion

| Elemento | Que hace ETAPE con el | Donde lo describe IBM y como lo clasifica |
|---|---|---|
| La palabra `IOCSSCQ` del IOCOM (desplazamiento X'0C') | La sustituye por la entrada de su bloque de paso mientras ETAPE esta activa (seccion 2) | z/OS MVS Data Areas Vol 2, GA32-0936-60, "IOCOM information", pp. 1103-1104: "Entry address for the STARTIO macro"; no esta en la lista de campos de interfaz |
| La macro `STARTIO` | ETAPE no la llama: se pone en el punto al que salta | SYS1.MODGEN; IBM la marca como material restringido.  No se documenta en Authorized Assembler Services Reference (SA23-1372-60 a SA23-1375-60) |
| `IOCPST`: la entrada de IECVPST (Post Status) | Termina por ella las E/S de sus unidades, como IOS | IOCOM, GA32-0936-60: fuera de la lista de interfaz |
| `IOCSMLG`, `IOCPRGID` | Pedir a IOS el area del EWA en un unit check; identificar la peticion | IOCOM: fuera de la lista de interfaz |
| Campos del IOSB (37) | Leer la peticion (UCB, programa de canal, ASID, driver) y escribir su final (estado, CSW, sense) | GA32-0936-60, "IOSB information", pp. 1123-1124: sin seccion de interfaz.  La macro `IECDIOSB` dice "DMTI" (diagnostico, modificacion o ajuste) |
| Campos del EWA (13) | Rellenar el area de trabajo del ERP de cinta en un unit check | z/OS MVS Data Areas Vol 1, GA32-0935-60, "EWA information": sin seccion de interfaz.  La macro `EWAMAP` dice "DMTI" |
| Macro `IOSGEN` | Poner y consultar en la UCB la marca de "no preparada" (y quitar la de intervencion requerida al acabar) | SYS1.MODGEN, sin clasificacion externa.  No se documenta en Authorized Assembler Services Reference |
| Macro `IOSINTRP` | Dar la interrupcion (Device End) que da una unidad real al cargar un cartucho | SYS1.MODGEN, material restringido de IBM.  No se documenta en Authorized Assembler Services Reference |
| Campos de la UCB fuera de la lista de interfaz (`UCBFLA`, `UCBSTAT`, `UCBVOLI`, `UCBFSCT`, `UCBFSEQ` y otros; `UCBSNSCT` de la extension comun) | El estado de la unidad, el volumen montado y el numero de bytes de sense | z/OS MVS Data Areas Vol 4, GA32-0938-60, "UCB information" |
| La extension de clase de cinta de la UCB (`UCBCX`, macro `IECUCBCX`) | Leer, de la copia que da `UCBSCAN`, la identidad de la unidad | Macro marcada como material restringido; no esta en Data Areas |
| `PSAGSCH7`, `PSALCLLI` (PSA); `CVTRLSTG`, `CVTEXT2` (CVT); algunos campos de SDWA, ASCB y ASSB | La entrada global de SCHEDULE para el SRB de una E/S y si se tiene el bloqueo local (PSA); el tamano de la memoria real, que acota sus lecturas de almacenamiento real (CVT); datos de recuperacion (SDWA) | Data Areas vols. 1, 3 y 4: fuera de la lista de interfaz de cada area |

La lista completa, con cada uso, esta en el inventario del proyecto.

### 1.3 Como se comprueban los campos

- De los accesos que el inventario atribuye a un campo de IBM, ninguno
  usa un numero sin comprobar: usan el simbolo de la macro de IBM o un
  numero que el propio ensamblado compara con la macro de IBM (seccion
  3.2).  La prueba de campos los mide en cada nivel (seccion 3.3).
- El inventario lista ademas varias docenas de accesos numericos cuyo
  bloque no puede probar.  Unos son areas propias de ETAPE con el nombre
  de un campo de IBM; otros pueden ser bloques de IBM (sobre todo el IOSB)
  a los que se llega por un registro cargado lejos.  Estan listados para
  revision; hasta revisarlos no se puede afirmar que no quede ningun
  numero sin guarda.

## 2. Por que STARTIO, y por que la palabra IOCSSCQ

### 2.1 Lo que necesita una unidad virtual

Una unidad de cinta recibe E/S de muchos sitios, no solo de los
programas que leen y escriben.  El campo IOSDVRID del IOSB identifica al
"driver" que pide cada E/S, y IBM lista mas de veinte: entre otros, "EXCP
driver", "VSAM driver", "Program Fetch driver", "ASM Driver", "Message
Display service", "Assign/Unassign service", "Dynamic pathing driver",
"DFSMS driver" y "Missing Interrupt Handler (MIH)" (GA32-0936-60, IOSB,
tabla 838, pp. 1136-1138).  El mismo IOSB lo crea, segun IBM, el "User of
the STARTIO service" (p. 1124).

Una unidad que no tiene hardware detras tiene que contestar a todas esas
peticiones, como lo haria una unidad real.  En una cinta, ademas de los
datos, llegan el mensaje de montaje (Message Display), la asignacion y su
liberacion (Assign/Unassign) y el grupo de caminos (Dynamic pathing).
ETAPE lo ha visto en z/OS: el VARY OFFLINE de una unidad manda un
UNASSIGN (driver X'10') y un SET PATH GROUP ID (driver X'11').

### 2.2 El punto de partida: IBM documenta la tecnica en un producto propio

IBM describe esta misma tecnica en la guia de un producto suyo de cinta
virtual, IBM Cloud Tape Connector for z/OS V2.1 User's Guide,
SC27-9403-06:

- p. 158: "The I/O interface intercepts any I/O request directed to the
  [...] virtual devices.  [...] This interface is implemented via a
  front-end to the MVS STARTIO routine."
- p. 595, mensaje HVT042E: al pararse, el componente que retira ese
  "front-end" puede encontrar el entorno cambiado, y IBM explica: "A
  common reason for this situation is that a third-party product has
  front-ended itself to the same environment."

Esto no convierte la entrada en una interfaz.  Muestra que IBM conoce y
usa el punto, y que preve que otro producto este en el mismo sitio.

### 2.3 Por que no los apendices de EXCP

Lo que documenta IBM (z/OS DFSMSdfp Advanced Services, SC23-6861-60):

- Los apendices son del programa que abre el DCB.  El sistema obtiene
  "DCB from the IOB, DEB from the DCB, UCB from the DEB" y, "If you have
  provided a start I/O (SIO) appendage, the system passes control to it"
  (p. 169).
- Se nombran en los parametros EXCP del DCB, solo hasta el final de la
  salida de OPEN del DCB; si no se codifican, "OPEN will ignore any value
  that your program sets" (p. 180).  Se cargan de SYS1.LPALIB o
  SYS1.SVCLIB con nombres IGG019WA a IGG019Z9 (pp. 199-202).
- El DEB lo construye OPEN en clave 5 y el sistema comprueba que es el
  suyo.  IBM no documenta ninguna forma de poner un apendice en el DEB de
  otro programa.
- Los apendices estan en el camino de EXCP.  La E/S de los otros drivers
  (asignacion, grupo de caminos, mensajes, la que genera el propio IOS)
  no lleva el IOB ni el DEB de ningun programa, y por eso no pasa por
  ningun apendice.

Lo que se midio.  Un programa sin autorizacion escribio a cinta con BSAM
(con y sin encadenamiento), con QSAM y con EXCP sin apendices.  En cuatro
momentos de cada paso guardo el DCB, el DEB y su vector de apendices.
Trampas SLIP PER en la entrada de la SVC de EXCP, en la casilla SIO del
vector y en el apendice de fin de canal, y GTF, dijeron cuando se llama a
cada casilla:

- El procesador de EXCP llama a la casilla SIO del DEB antes de cada EXCP
  de BSAM y de QSAM, tambien en las E/S de etiquetas de OPEN y CLOSE.
- En los cuatro casos esa casilla tiene la entrada vacia de IBM (un
  retorno inmediato dentro del procesador de EXCP): SAM no pone apendice
  SIO.  Con encadenamiento solo tienen modulo de IBM las casillas de fin
  de canal y de fin anormal.

Conclusion: el camino existe y se recorre, pero no es de nadie mas que del
programa que abre el DCB, y no ve la E/S que no es de EXCP.  No sirve para
una unidad.

### 2.4 Por que no otras salidas, ni un tipo de unidad propio

- **Salidas OCE.**  IBM las define para que la gestion de cintas no tenga
  que tocar bloques de control ni mandar programas de canal: "The open,
  close, and end-of-volume (EOV) tape management exits allow tape
  management systems to avoid changing system control blocks or issuing
  channel programs against tapes in order to maintain a tape inventory"
  (SC23-6850-60, p. 76).  Reciben datos de OPEN, CLOSE y EOV, no
  programas de canal.  ETAPE las usa para eso.
- **Salidas de IOS.**  No existen.  La lista de salidas del "Dynamic
  Exits Facility" no tiene ninguna de IOS ni de inicio o fin de E/S (z/OS
  MVS Installation Exits, SA23-1381-60, cap. 1).
- **Un tipo de unidad propio, con UIM.**  Una UIM describe un tipo de
  unidad para HCD y para construir sus UCB (z/OS MVS Device Validation
  Support, SA38-0697-60, cap. 1); no procesa E/S.  La UIM apunta a una
  tabla de descripcion del dispositivo (DDT) cuyas rutinas si verian la
  E/S de la unidad, pero la DDT no tiene seccion de interfaz (GA32-0935-60,
  "DDT information", p. 997) y su macro dice "DMTI".  Ademas obliga a un
  tipo de unidad que no es de IBM, que OAM, DFSMSrmm y SMS no tratan como
  una 3480, 3490E o 3590, y pide el nucleo y un IPL.  No gana ninguna
  interfaz y pierde el tipo estandar.

### 2.5 La palabra IOCSSCQ

- IBM la describe asi: IOCOM, desplazamiento X'0C', "X'80000000'+IOSVSSCQ
  Entry address for the STARTIO macro" (z/OS MVS Data Areas Vol 2,
  GA32-0936-60, "IOCOM information", pp. 1103-1104; pagina de IBM Docs
  "IOCOM information", ultima actualizacion 18-06-2025).
- La misma pagina dice que "ONLY the following fields are part of the
  programming interface information" y da doce campos.  IOCSSCQ no esta.
- La macro STARTIO esta en SYS1.MODGEN, marcada como material restringido
  de IBM, y no se documenta en Authorized Assembler Services Reference.
- Lo que hace la macro, en nuestras palabras: en su forma con IOSB, en
  cada llamada lee la direccion de IOCSSCQ (por la CVT y CVTIXAVL) y salta
  a ella.  Por eso, cambiando esa palabra, ETAPE recibe las peticiones de
  todos los que usan la macro sin cambiar ni un byte del codigo de IBM.
  La otra forma, con SRB, pasa por la palabra IOCSTIO (2.6).
- Las otras formas de ver esa E/S son cambiar instrucciones dentro de
  IOSVSSCQ (codigo de IBM) o una DDT propia, con un tipo de unidad que no
  es de IBM (2.4).
- IBM si documenta poner un "front end" a una SVC: "A common programming
  technique is to intercept an SVC routine by inserting another program
  in the path" (z/OS MVS Authorized Assembler Services Guide,
  SA23-1371-60, cap. 23, pp. 453-454), con un servicio para hacerlo
  (SVCUPDTE) y su serializacion.  Para IOS no hay nada equivalente.  ETAPE
  aplica la misma disciplina por su cuenta (seccion 3.4).

Que hace ETAPE con cada peticion: un filtro de coste constante mira si la
unidad es suya.  Si no lo es, la pasa a la rutina de IBM sin mas.  Si lo
es, ETAPE ejecuta el programa de canal y termina la peticion por Post
Status, como IOS.  El coste medido para la E/S de otros dispositivos, en
serie, es de unos 0,54 microsegundos por E/S.

### 2.6 La prueba de las entradas

IOCOM tiene tres palabras que arrancan E/S: IOCSSCQ (la de ETAPE),
IOCSTIO (+X'1C', "Entry address of the compatibility STARTIO macro", la
forma con SRB) e IOCSCP (+X'8C', "Entry address of the start
channel-program service routine").  IBM no dice quien llama a las dos
ultimas ni si siguen por IOSVSSCQ.  La pregunta es si alguna E/S de una
unidad de ETAPE llega a IBM sin pasar por la palabra IOCSSCQ.

Lo que se hizo, con ETAPE activa: trampas SLIP PER, una cada vez y con
traza a GTF, en la entrada de ETAPE (con un filtro por numero de unidad),
en las rutinas de IOCSTIO y de IOCSCP (sin filtro) y en la rutina
IOSVSSCQ de IBM (con el filtro); y GTF para SSCH, HSCH, CSCH y MSCH de
las unidades de ETAPE.  Cuatro situaciones con cada trampa: un trabajo
que abre, escribe y cierra; un trabajo cancelado con la E/S en curso; un
VARY OFFLINE del operador; y un ciclo de DEACTIVATE y ACTIVATE (VARY por
IEEVARYD).

Resultado:

- Toda la E/S de las unidades de ETAPE entro por la entrada de ETAPE.
- La rutina IOSVSSCQ de IBM no recibio ninguna peticion de una unidad de
  ETAPE.
- En lo que guardo la traza, IOCSTIO e IOCSCP no se usaron para ninguna
  unidad de ETAPE.
- GTF no vio ningun SSCH, HSCH ni CSCH de las unidades de ETAPE; solo los
  MSCH del VARY, que no seleccionan la unidad.

Limites.  No cubre otras situaciones (MIH, recuperacion de caminos, ERP,
EOV), ni la E/S que IOS pida para una unidad con la STC caida.  IOCSCP se
trazo sin filtro de unidad y su traza dio la vuelta: queda por medir con
filtro.  Es un sistema de pruebas.  Una version anterior dejaba escapar
al canal, durante el DEACTIVATE, la E/S del VARY OFFLINE; se corrigio
cambiando el orden del DEACTIVATE, y esta prueba confirma que hoy no se
escapa en ese caso.

## 3. Salvaguardas

### 3.1 Puerta de version

- En el ACTIVATE, antes de tocar las salidas OCE, IOS o una unidad, ETAPE
  lee ECVTPSEQ (CVT, CVTECVT, ECVTPSEQ: los tres son campos de interfaz;
  GA32-0935-60, ECVT).
- Solo acepta los valores exactos de z/OS 3.1 (X'01030100') y 3.2
  (X'01030200').  Cualquier otro, una mod level nueva incluida, da
  `ETAP565E Z/OS vv.rr.mm NOT VALIDATED FOR ETAPE - ACTIVATE REJECTED` y
  el ACTIVATE no sigue.
- No hay forma de saltarse la puerta.

### 3.2 Guardas de ensamblado sobre los campos de IBM

- Los campos de IBM se alcanzan por el simbolo de su macro o por un
  numero que el ensamblado comprueba contra la macro.  Si el
  desplazamiento de IBM no es el escrito, el ensamblado falla.  Quedan
  accesos numericos por revisar (1.3).
- Los desplazamientos de IOCOM y de la CVT que usa la instalacion salen de
  las macros de IBM.  Una guarda de ensamblado comprueba que IOCOMWPT e
  IOCSSCQ forman una doble palabra alineada; si un nivel de z/OS lo
  cambiara, ETAPE no ensamblaria.
- El build se ensamblo con las macros de z/OS 3.2 y en un sistema 3.2:
  todos los CSECT son identicos a los del build de 3.1.

### 3.3 La prueba de campos de cada nivel

- La pasa el proyecto: un trabajo que solo ensambla (no crea modulos) con
  las macros de ese nivel, y cuyo resultado compara con el inventario.
- La ultima de los dos niveles, el 02-11-2026, midio los 179 campos que se
  usaban entonces.  En z/OS 3.1 y en z/OS 3.2 (en un sistema 3.2 y con las
  macros de 3.2): **ningun campo usado cambia**.  Los pocos campos que
  ETAPE empezo a usar despues se alcanzan como dice la seccion 3.2, y el
  driver se ensambla en los dos niveles.  En 3.2 cambian cinco campos que
  ETAPE no usa (finales de bloque que crecen, un campo reservado y una
  constante).
- La prueba se repite en cada nivel nuevo, antes de anadirlo a la puerta
  de version.

### 3.4 Instalacion solo sobre la entrada de IBM, y atomica

1. `NUCLKUP BYNAME` da la direccion de IOSVSSCQ (servicio documentado).
   ETAPE la compara con IOCSSCQ.  Si no coinciden: `ETAP713E ANOTHER
   STARTIO HOOK`, y no se cambia nada.  Si la busqueda falla: `ETAP714E`.
2. La unica excepcion es el bloque de paso que dejo una instancia anterior
   de ETAPE, que lleva a esa misma direccion de IBM: asi lo reclama la
   STC siguiente (3.5).
3. El cambio es un `DATOFF INDCDS` (servicio documentado) sobre la doble
   palabra {IOCOMWPT, IOCSSCQ}, que espera exactamente el valor
   comprobado.  IOCOMWPT se reescribe igual.  Si algo cambio la palabra
   entre medias: `ETAP444E VECTOR CAS REJECTED`, y no se cambia nada.
4. ETAPE nunca se encadena detras de otro producto.

### 3.5 Retirada sin IPL, y lo que queda

- Un DEACTIVATE normal devuelve a IOCSSCQ la direccion de IBM, solo si la
  palabra sigue teniendo la entrada de ETAPE: `ETAP096I STARTIO HOOK
  REMOVED`.  No hace falta un IPL.
- El bloque de paso de ETAPE (8 KB en almacenamiento comun) se queda hasta
  el IPL, a proposito: un llamante que leyo la palabra antes de la
  retirada puede entrar despues, y tiene que encontrar codigo valido.  Un
  bloque sirve para 128 activaciones y se reutiliza mientras no cambien
  el build ni los rangos de unidades.  Con mas de 1 MB de bloques sale
  `ETAP573W`: planificar un IPL.
- Si la STC acaba por CANCEL o ABEND, el bloque sigue en la palabra para
  que ningun trabajo se quede esperando: la E/S de una unidad de ETAPE que
  un trabajo tiene acaba con error de E/S (nunca llega al dispositivo), y
  la de los demas dispositivos pasa a IBM.  La STC siguiente lo reclama en
  su ACTIVATE; un DEACTIVATE sin ACTIVATE lo quita si ninguna unidad de
  ETAPE esta asignada.
- El DEACTIVATE se rechaza mientras un trabajo tenga asignada una unidad
  de ETAPE (`ETAP515W` por unidad y `ETAP516W`).  No cambia nada; se
  repite cuando acaban los trabajos.  Tambien si z/OS no deja fuera de linea
  una unidad libre (`ETAP513W` y `ETAP749W`): el gancho no se quita con una
  unidad en linea.

### 3.6 Ninguna orden de ETAPE llega al canal

Cada unidad tiene un subcanal real.  Una peticion que rodeara a ETAPE
daria un SSCH en ese subcanal.  Con GTF (SSCH, HSCH, CSCH y MSCH de las
unidades) no se vio ningun SSCH, HSCH ni CSCH de las unidades de ETAPE en:

- un ciclo completo de ACTIVATE y DEACTIVATE, con sus VARY;
- el juego de regresion: EOV de entrada y de salida, varios ficheros,
  lectura hacia atras y DFSMSdss;
- `DS P`, `DS QT` y `D M=DEV`;
- una lectura retenida mas de 3 minutos (el MIH no actua);
- `F ETAPESRV,FAIL,UNIT=`, el CANCEL de un trabajo con la E/S retenida y
  un DEACTIVATE rechazado;
- las cuatro situaciones de la prueba de entradas (2.6).

Solo llegan al subcanal los MSCH del VARY, que no seleccionan la unidad.
Medido en el sistema de pruebas del proyecto; GTF puede no registrar
todas las clases de arranque (por ejemplo la E/S autonoma).

### 3.7 Proteccion de almacenamiento

ETAPE ejecuta el programa de canal en lugar del canal, asi que debe
aplicar la proteccion de almacenamiento que aplicaria el canal.  Prueba:
un programa sin autorizacion (estado problema, clave 8) mando EXCP a una
unidad de ETAPE.

- Escritura desde un area de clave 9 protegida contra lectura, directa y
  por IDAW a traves de pagina.
- Lectura hacia un modulo en clave 0 (directa y por IDAW a traves de
  pagina) y hacia un area de clave 9.

Resultado: los cinco casos acabaron con ECB X'41' y estado de subcanal
X'10' (comprobacion de proteccion).  No se movio ningun dato, la cinta no
se movio y los blancos de lectura quedaron igual.  Los casos de control
acabaron bien (X'7F').  Diferencias con un canal, sin debilitar la
proteccion: el estado de unidad es 00 en vez de CE+DE, en una lectura
rechazada la cinta no avanza, y no sale IOS000I.

### 3.8 Mantenimiento de IBM sobre IOSVSSCQ

IBM corrige IOSVSSCQ con PTF.  Dos ejemplos de IOS:

- APAR OA57022 (cerrado el 30-05-2019, HIPER): cambia "IOS STARTIO
  processing"; entre sus modulos, IOSVSSCQ.
- APAR OA60027 (cerrado el 14-10-2020): una ventana de tiempo en la E/S
  "idle with work queued"; sus modulos son IOSVSSCQ, IOSRMIHP e IOSVSCHR.

Ademas, z/OS 3.2 ya cambio el destino de otras palabras del IOCOM; IOCSSCQ
y la macro STARTIO siguen iguales que en 3.1.  Lo que no es interfaz puede
cambiar en cualquier PTF o nivel.

ECVTPSEQ no cambia con un PTF: la puerta de version no ve el
mantenimiento.  El proyecto ha pasado la prueba de campos y su regresion
en cada nivel que admite la puerta de version, pero no con cada PTF.  Por
eso, tras aplicar mantenimiento de IOS, del nucleo o de DFSMSdfp
(OPEN/CLOSE/EOV), o al subir a otro nivel que ETAPE admite, y antes de
trabajo real, la instalacion hace esto, sin ningun otro trabajo en las
unidades de ETAPE:

1. Un ACTIVATE sin `ETAP565E`, `ETAP713E`, `ETAP714E` ni `ETAP444E`.
2. El trabajo de prueba, `ETAPTEST.jcl` (`INSTALL.md`, 6): todos los
   pasos, RC 0.
3. La recuperacion, con un trabajo normal que lee una cinta:
   - DEACTIVATE mientras el trabajo tiene su unidad: rechazado, nada
     cambia (`ETAP515W`, `ETAP516W`).
   - CANCEL del trabajo: acaba en segundos, y la unidad sirve al trabajo
     siguiente.
   - Otro, con el servidor de cintas parado a mitad: su lectura queda
     retenida (`ETAP310W`), y `F ETAPESRV,FAIL,UNIT=dddd` la termina con
     error de E/S.
   - El servidor arrancado otra vez y sin trabajos: DEACTIVATE
     (`ETAP096I`, `ETAP011I`), ACTIVATE y `ETAPTEST.jcl` de nuevo.

Cualquier desviacion se trata como un defecto antes de seguir.

## 4. Declaracion de soporte

- **ETAPE no es un producto de IBM.**  IBM no lo soporta ni lo respalda.
- **Niveles probados:** z/OS 3.1 y z/OS 3.2.  En 3.2, el build ensamblado
  en el propio sistema da los mismos CSECT que en 3.1, y pasan el juego de
  regresion de 3.2 y la recuperacion sin IPL.  Cualquier otro nivel lo
  rechaza la puerta de version.
- **Tras mantenimiento de z/OS:** la revalidacion de 3.8, antes de trabajo
  real.  Es tarea de la instalacion.
- **Un problema con ETAPE activo:** reproducirlo despues de un DEACTIVATE
  normal (`ETAP096I`) antes de abrirlo a IBM.  Si la STC acabo mal, el
  bloque de ETAPE sigue en el camino de la E/S hasta que la STC siguiente
  lo reclame y se desactive, o hasta el IPL.
- **Convivencia:** ETAPE no convive con otro software que se ponga delante
  de STARTIO en el mismo sistema, por ejemplo la funcion que describe
  SC27-9403-06.
- **Lo que no esta medido:** un servidor IBM Z de produccion; la entrada
  IOCSCP con filtro de unidad; las situaciones de 2.6 que no cubre la
  prueba.

La posicion de ETAPE, en un parrafo:

> La entrada de STARTIO no es una interfaz de programacion de z/OS: IBM
> define el campo IOCSSCQ en z/OS MVS Data Areas (GA32-0936-60) fuera de la
> lista de campos de interfaz, y la macro STARTIO es material restringido
> de IBM.  IBM usa este mismo punto en un producto propio (SC27-9403-06,
> p. 158).  ETAPE lo usa sabiendolo y asume su mantenimiento: comprueba en
> cada version de z/OS, antes de darla por buena, que los campos y la
> entrada que usa no han cambiado.

## Apendice A. Preguntas frecuentes de un revisor de IBM

Cada respuesta dice lo que documenta IBM, lo que se midio y, si la
respuesta todavia es debil, lo que falta o esta previsto.

**A.1 Por que no los apendices de EXCP, que son la forma documentada de
ver un programa de canal?**
Porque son de un DCB: los nombra el programa que lo abre, solo en la
forma EXCP del DCB, y se llega a ellos por "DCB from the IOB, DEB from the
DCB" (SC23-6861-60, pp. 169, 180, 199-202).  Un DCB de BSAM o QSAM no
tiene parametros de apendice, y la E/S de los otros drivers no pasa por
ninguno.  La prueba de 2.3 lo confirma: la casilla SIO se llama en cada
EXCP de SAM, pero esta vacia, y no hay forma documentada de llenarla para
el DCB de otro programa.  Respuesta solida.

**A.2 Por que no las salidas de OPEN, CLOSE y EOV?**
IBM las define para que la gestion de cintas no mande programas de canal
(SC23-6850-60, p. 76).  Dan datos de OPEN, CLOSE y EOV, no la E/S.  ETAPE
las usa para eso.  Respuesta solida.

**A.3 Por que no un tipo de unidad propio, con UIM y una DDT?  La salida
de inicio de E/S de la DDT es el gancho por unidad que IOS ya tiene.**
La DDT no es mas interfaz que IOCSSCQ: no tiene seccion de interfaz
(GA32-0935-60, p. 997) y ningun manual da el enlace de sus rutinas.
Obliga a un tipo de unidad que no es de IBM, que OAM, DFSMSrmm y SMS no
tratan como una cinta estandar, y pide el nucleo y un IPL.  Respuesta
adecuada; es la que mas se discutira.  Falta: una comparacion escrita de
los dos disenos y la medida del coste para los demas dispositivos (A.11).

**A.4 Por que STARTIO?**
Porque es la entrada por la que los drivers de IOS piden E/S: el IOSB lo
crea el "User of the STARTIO service" y los drivers son mas de veinte
(GA32-0936-60, pp. 1123-1124 y 1136-1138).  Es tambien el punto que
describe IBM para su propia cinta virtual (SC27-9403-06, p. 158).  Las unidades tienen
subcanal real; GTF no ve ninguna E/S suya en el canal (3.6).  Respuesta
adecuada.  Falta: repetir GTF en un servidor IBM Z de produccion.

**A.5 Por que la palabra IOCSSCQ y no otro sitio?**
Porque la macro STARTIO la lee en cada llamada: cambiarla no toca ni un
byte del codigo de IBM.  Antes de cambiarla, ETAPE comprueba con NUCLKUP
que tiene la direccion de IOSVSSCQ (3.4).  Respuesta adecuada; depende de
A.6.

**A.6 Y IOCSTIO, IOCSCP, y el codigo que salta directamente a
IOSVSSCQ?**
IBM no dice como siguen IECVSTIO ni IOSVSCP, ni si algun modulo de IOS
salta directamente a IOSVSSCQ.  La prueba de 2.6 midio las tres entradas
y la rutina IOSVSSCQ real: ninguna E/S de una unidad de ETAPE llego a IBM
sin pasar por ETAPE en esas cuatro situaciones.  Respuesta adecuada para
lo medido.  Falta: IOCSCP con filtro de unidad, y las situaciones MIH,
recuperacion de caminos, ERP y EOV, en cada nivel.

**A.7 Que pasa cuando IBM cambie IOSVSSCQ o el IOCOM?**
Un nivel nuevo lo para la puerta de version.  Una palabra que apunte a
otra rutina la para NUCLKUP (`ETAP713E`): falla en seguro.  Un campo que
se mueva lo ven las guardas de ensamblado y la prueba de campos.  Lo que
no ven: un PTF que cambie el comportamiento de IOSVSSCQ o de quien la
llama sin cambiar el nivel, la direccion ni un desplazamiento.  Para eso
esta la regla de 3.8, que hoy depende de la instalacion.  Respuesta
adecuada para niveles y debil para PTF.  Previsto: repetir la prueba de
entradas (2.6) en cada nivel.  Pendiente de decidir: que el ACTIVATE
compruebe el nivel de servicio de los modulos de IOS que importan
(IOSVSSCQ, IECVSTIO, IOSVSCP, IECVPST) y avise si no esta validado.

**A.8 Como se serializa el cambio, si el IOCOM no tiene bloqueo?**
IBM dice "Serialization: None for the readable portion of the IOCOM"
(GA32-0936-60, p. 1104).  ETAPE usa un servicio documentado, `DATOFF
INDCDS`, que espera exactamente el valor comprobado (3.4).  Un llamante
que leyo la palabra antes del cambio entra en la rutina de IBM, que es
correcto; uno que la leyo antes de la retirada entra en ETAPE, y por eso
el bloque de paso no se libera nunca.  Respuesta adecuada.  Falta: hoy
ETAPE no comprueba, mientras esta activa, que la palabra siga siendo
suya; solo lo ve el DEACTIVATE (A.10).

**A.9 Un trabajo se cancela con la E/S en curso, o cae la STC: quien
acaba la peticion?**
La regla de ETAPE: toda E/S que acepta tiene siempre un dueno capaz de
acabarla, bien o con unit check; ante la duda, unit check, y nunca se
repite una escritura incierta.  El MIH no actua sobre una E/S que ETAPE
retiene (3.6): la acaba uno de los caminos de la tabla.  "Retenida" es
una E/S que ETAPE acepto y aun no acabo (esperando el montaje, al
servidor o la continuacion de su programa de canal).  "ERA 47" es el
unit check de volumen cercado (`IOS000I ...FEN` en una 3480).  Las
pruebas son del sistema de pruebas del proyecto.  Varias retienen una E/S
a voluntad con una orden de laboratorio, `TEST,HOLD`, que solo actua con
`TESTULDW` en ETAPECFG (A.12); se dice cuando.  En ninguna de estas
pruebas hizo falta un IPL.

| Caso | Quien acaba la peticion y como | Que ve el trabajo | Como vuelve la unidad, sin IPL | Prueba en z/OS | Huecos |
|---|---|---|---|---|---|
| (1) CANCEL de un trabajo con una E/S de datos (EXCP, BSAM, QSAM) que ETAPE retiene | El gestor de recursos de la tarea que acaba (en el bloque de paso, 3.5) para la peticion y despierta a su dueno, que la acaba por Post Status con IOSCOD X'48' (purgada), como IOS una peticion purgada: `ETAP627I` en el log del trabajo.  Si el dueno no la acaba en unos 2 s: `ETAP628W ... R=5`, y la suelta el barrido del gestor (`ETAP350W`) | S222 en segundos.  Si escribia, el CLOSE de la terminacion da `IEC210I 214-0C` (de IBM) y ETAPE `ETAP261W` (fin anormal del fichero, sin vaciado) | Libre con la desasignacion; la usa el trabajo siguiente | 30-10 y 06-11-2026: con otros 64 trabajos en marcha, cuatro cancelados escribiendo o leyendo: S222 en segundos; despues las 256 unidades reutilizadas, 256 de 256 CC 0000 (entonces la soltaba el barrido: `ETAP353W`, `ETAP350W`).  17-11: 64 lecturas retenidas con `TEST,HOLD` y canceladas a la vez: 64 S222 y 64 `ETAP627I`, LOGREC sin registros y ninguna celda de la reserva de RQE de z/OS retenida; dos de las unidades reutilizadas, CC 0000.  18-11: lo mismo con una.  20-11: un trabajo cancelado en plena escritura, sin orden de laboratorio: S222, `ETAP627I`, `IEC210I 214-0C` y `ETAP261W`; el volumen no queda retenido | El camino de reserva (`R=5`) se probo con un ajuste de laboratorio (17-11): el trabajo acabo S222, pero queda el resto de (3) y z/OS anoto en LOGREC abends de su propia recuperacion (S047B, C78-48) |
| (2) CANCEL de un trabajo que espera su montaje (su OPEN tiene una E/S retenida) | ETAPE no la acaba: la recuperacion de OPEN/CLOSE/EOV de z/OS ya la purgo y la dio por acabada.  ETAPE no la toca (`ETAP628W ... R=1`) y suelta su lado (`ETAP350W`) | S222 en segundos (7 s en la prueba); la desasignacion, enseguida (`IEF234E`) | Libre, sin volumen; la usa el trabajo siguiente | 17-11-2026: un trabajo esperando su montaje, sin servidor, `C`: S222 en 7 s y `ETAP628W R=1`; ninguna de las trampas SLIP armadas para un abend (C78, 47B) salto; el siguiente trabajo en esa unidad, CC 0000.  18-11: lo mismo, con un volcado para el analisis de (3) | El resto de (3): es el caso mas frecuente de (3) |
| (3) CANCEL con una E/S del propio OPEN, CLOSE o EOV retenida (limitacion conocida) | Como (2): la recuperacion de OPEN/CLOSE/EOV de z/OS la purga y la da por libre antes que los gestores de recursos.  Con DFSMSdss, un volcado mostro su area de trabajo ya liberada cuando ETAPE ve el fin de la tarea: acabarla entonces seria un program check en clave 0.  ETAPE no la toca: `ETAP628W ... R=1`, y suelta su lado | S222.  Con DFSMSdss, ademas, un `IOS000I` de las E/S de la propia recuperacion de z/OS y, una vez (17-11), un abend de sistema anotado en LOGREC al acabar la subtarea (C78-30) | Libre; la usa el trabajo siguiente | 17-11-2026, y otra vez el 18-11: DFSMSdss con la E/S de su OPEN retenida con `TEST,HOLD`, `C`: S222 y `ETAP628W R=1`.  17-11: el siguiente trabajo en esa unidad, CC 0000.  18-11: `$P` y `$S` del iniciador de un suceso anterior: su celda de SQA quedo libre al acabar su espacio de direcciones | Por suceso queda en la memoria comun una celda de 136 bytes de SQA y cuatro de 256 bytes (1 KB en total) de ESQA (con DFSMSdss, tambien una pagina fija del iniciador) hasta que acaba el espacio de direcciones del iniciador; sin IPL (ETAPE_ADMIN_GUIDE.md 9.5).  Medido el 29-12-2026: al acabar el iniciador se liberan las cinco.  El CANCEL dentro de un EOV no se ha probado aparte |
| (4) CANCEL en el CLOSE mientras ETAPE espera a que el servidor haga durable el fichero | No es una E/S de IOS: es la espera de la salida OCE del fin de fichero (IFG019VM).  Su rutina de recuperacion de tarea (ESTAEX) suelta lo que la salida tenia tomado: `ETAP583W` | S222.  Lo que el servidor no confirmo no se repite | Libre; el DEACTIVATE, aceptado (nada quedo tomado) | 05-11-2026: un proxy de pruebas del proyecto retuvo 120 s la respuesta del servidor al vaciado del fin de fichero; `C` en esa espera: S222 y `ETAP583W`; DEACTIVATE aceptado; otro trabajo en la misma unidad, CC 0000 | El fin de fichero siguiente de esa unidad sin un ACTIVATE entre medias, no probado |
| (5) `F ETAPESRV,FAIL,UNIT=dddd` sobre una E/S retenida | El operador: ETAPE la acaba con unit check, ERA 47 (`ETAP318I`).  Una lectura que espera a un servidor que no puede servirla: `ETAP313I`, y cada E/S siguiente del volumen igual hasta su descarga.  FAIL acaba la E/S, no el trabajo | `IOS000I ...FEN` en el mismo segundo y su error de E/S: en las pruebas RC 12 (la SYNAD del programa), o S413 si era la lectura del OPEN; un programa con un bucle NOP+TIC recibio el unit check, siguio y acabo RC 8 | La usa el trabajo siguiente, sin ciclo | 30-10 y 06-11-2026, con carga: sobre un programa de canal sin fin (NOP+TIC): `ETAP318I`, RC 8.  14-11: una lectura que el servidor no podia servir: `ETAP313I`; z/OS pidio al operador `IEC613A`, como con una unidad real; la unidad reutilizada.  18-11: una lectura retenida con `TEST,HOLD`: RC 12; la unidad reutilizada, CC 0000 | Sin E/S retenida no hace nada (`ETAP315W`) |
| (6) Una E/S aceptada que se queda sin quien la acabe (huerfana) | El barrido del gestor de ETAPESRV, que la busca solo: la acaba con unit check, ERA 47, en un minuto aproximadamente (`ETAP325W`).  Tambien `FAIL,UNIT=` (`ETAP319I`) y el DEACTIVATE, que barre antes de desinstalar | Su error de E/S (`IOS000I ...FEN`) | La usa el trabajo siguiente, sin ciclo | 12-11-2026: una huerfana creada con una orden de laboratorio (`TEST,ORPHAN`); sin ninguna orden mas, el barrido la acabo a los 64 s; el trabajo acabo RC 12; la unidad reutilizada, CC 0000.  La misma acabada con `FAIL,UNIT=`: `ETAP319I` | La huerfana de la prueba es artificial |
| (7) DEACTIVATE con unidades asignadas | Nadie: se rechaza sin cambiar nada (`ETAP515W` por unidad, `ETAP516W`); las E/S siguen | Nada | Sigue en servicio; el DEACTIVATE se repite cuando acaban los trabajos (`ETAP011I`) | 30-10 y 06-11-2026, con 64 y con 256 trabajos en marcha: rechazado, y todos acabaron CC 0000; despues, aceptado.  18-11: lo mismo con una lectura retenida | - |
| (8) CANCEL o ABEND de ETAPESRV con E/S aceptadas y trabajos con unidades | El gestor de recursos del espacio de direcciones de la STC (en la copia fija de IFG019VM, que no se libera) despierta al trabajador de cada E/S que la STC habia aceptado, y este la acaba con unit check.  La E/S nueva de una unidad asignada la acaba el bloque de paso (3.5), con CE+DE+UC y el sense del tipo de unidad, para el ERP de cinta.  La STC siguiente (`S ETAPESRV`, `F ETAPESRV,ACTIVATE`) reclama a la anterior | Su error de E/S, sin esperar al CANCEL ni pedir `IOS003A`: `IOS000I ...FEN` (3480), `...EQC` (3490E) o `...IOE` (3590), y el de su programa (`IEC020I 001-3`, `IEC212I 414-08`, `ADR347E` y RC 16 de DFSMSdss; S001 sin SYNAD, como con una unidad real).  Una lectura retenida: su error de E/S (RC 12).  El CLOSE o EOV de un fichero de salida cuyos ultimos bloques no habian llegado al servidor: `ETAP070E` y ABEND U0326, y el fichero se escribe otra vez | La STC siguiente la prueba y la devuelve al servicio; una que no puede probar queda aislada (`ETAP307W`) y vuelve con `F ETAPESRV,RECOVER,UNIT=` (`ETAP450I`) | 15-11-2026: `C ETAPESRV` con trabajos escribiendo (QSAM, BSAM y DFSMSdss; 3480, 3490E y 3590), sin STC siguiente: ocho escritores acabaron solos en 4 s; con la STC siguiente 60 s despues, DFSMSdss acabo en la reclamacion (RC 16); `C ETAPESRV` y el CANCEL del trabajo en los dos ordenes, sin cuelgue; un ABEND de la STC por su propia recuperacion, provocado con una orden de laboratorio: un escritor y otro trabajo con una unidad acabaron solos.  18-11, cuatro veces: `C ETAPESRV` con una lectura retenida con `TEST,HOLD`: la lectura acabo sola (RC 12), la STC siguiente sin avisos y la unidad reutilizada, CC 0000 | `FORCE ETAPESRV`: z/OS lo rechaza sin un CANCEL antes (`IEE838I`, 15-11), y despues del CANCEL no hace falta.  Una STC siguiente de un build que cambia el bloque de paso no reclama a la anterior: hay que conservar la biblioteca de carga anterior (ETAPE_ADMIN_GUIDE.md 9.4).  Sin STC siguiente las unidades no vuelven a servir (los trabajos si acaban) |
| (9) FORCE de un trabajo con una E/S retenida | Sin fin de tarea, (1) no corre: el barrido del gestor ve que el espacio de direcciones que pidio la E/S ya no existe y la suelta (`ETAP350W`); `FAIL,UNIT=` y el DEACTIVATE tambien | El trabajo ya no existe | Con la desasignacion de z/OS | No probado en z/OS.  Dos intentos (03-10 y 28-10-2026): z/OS exige el CANCEL antes del FORCE, el CANCEL acabo el trabajo en segundos y el FORCE dio `IEE341I ... NOT ACTIVE` | El camino solo esta probado en las pruebas locales del codigo, no en z/OS |
| (10) Fin del espacio de direcciones del trabajo sin fin de tarea | Para la espera de la salida OCE en el fin de un fichero, su gestor de recursos de espacio de direcciones (en IFG019VM) suelta lo tomado: `ETAP584W`.  Para una E/S retenida, el barrido, como en (9) | - | Libre; el DEACTIVATE, aceptado | 05-11-2026: con un ajuste de laboratorio que quita la recuperacion de tarea de esa espera, un trabajo cancelado en ella dejo la salida tomada; `$P` del iniciador acabo su espacio de direcciones: `ETAP584W`, lo tomado suelto, DEACTIVATE aceptado y el trabajo siguiente en la unidad, CC 0000.  18-11: el resto de (3) se libera al acabar el espacio del iniciador | Con una E/S retenida en ese momento: no probado en z/OS, como (9) |
| (11) El servidor de cintas cae o deja de contestar durante una lectura | Nadie la acaba: ETAPE la retiene (el trabajo espera, como con una unidad que no responde), reconecta la unidad, vuelve a montar el volumen y repite la lectura por su posicion: `ETAP310W` cada minuto, `ETAP311I` al volver.  Si no puede (`ETAP312E`): `FAIL,UNIT=`, como en (5).  Las demas unidades siguen | Si el servidor vuelve, nada: la lectura sigue | Sigue sirviendo, con una sesion nueva | 13-11-2026: un corte de red mudo a mitad de lectura (proxy de pruebas): `ETAP310W` a los 60 s; la lectura siguio sola cuando el servidor solto la sesion vieja (unos 90 s), CC 0000.  18-11: el proceso del servidor terminado de golpe con una lectura retenida con `TEST,HOLD`, y en otra prueba su contenedor: `ETAP310W`, el servidor arrancado otra vez, `ETAP311I`, CC 0000.  14-11: el caso sin vuelta, en (5) | Sin servidor el trabajo espera sin limite de tiempo, a proposito: lo acaba `FAIL` o un CANCEL |
| (12) El servidor de cintas cae durante una escritura | ETAPE acaba la escritura con unit check, ERA 47, sin repetirla: lo que el servidor no confirmo durable es incierto.  El servidor deja el volumen retenido (ETAPE_ADMIN_GUIDE.md 6.5).  La sesion de la unidad se retira en su descarga (`ETAP226E`, `ETAP339I`) | Su error de E/S (`IOS000I`, ERA 47; `IEC020I 001-3`; S001 sin SYNAD) | La usa el trabajo siguiente, sin ciclo, con el servidor de vuelta | 14-11-2026, con dos nodos de servidor (ETAPE_ADMIN_GUIDE.md 4.4): el nodo activo congelado, y en otra prueba terminado, con trabajos escribiendo y leyendo: los escritores acabaron con su error de E/S (ERA 47, `IEC020I 001-3`) y sus volumenes quedaron retenidos; los lectores siguieron (`ETAP311I`); las unidades reutilizadas, 32 de 32 CC 0000 | Con un solo servidor, solo el corte de (13).  No repetido con el build de hoy |
| (13) Corte de la conexion TCP durante una escritura | Como (12): unit check, ERA 47, sin repetir.  Si el corte cae en una sincronizacion, la orden que la pidio acaba con error, como en una unidad cuyo vaciado del buffer falla | Escribiendo: S001 en un segundo (`IOS000I ...FEN`, `IEC020I 001-1`, sin SYNAD).  En la sincronizacion del OPEN, S413-38; en la del CLOSE, S214-0C; en el vaciado del fin de fichero, U0326 de la salida de ETAPE (`ETAP073E FLUSH FAILED`); en el de la descarga, CC 0000 (lo escrito ya era durable) | La sesion se retira en la descarga (`ETAP339I`); el montaje siguiente abre otra, sin ciclo | 10-10-2026: un proxy de pruebas cerro todas las conexiones y rechazo las nuevas durante 10 s con 1, 4 y 16 trabajos escribiendo: todos S001 en un segundo; despues las 16 unidades reutilizadas sin ciclo, 16 CC 0000.  29-10: el corte en cada uno de los cuatro puntos de sincronizacion de un ciclo de escritura, uno por prueba: los codigos de la columna anterior; cada vez la unidad reutilizada, CC 0000 | No repetido con el build de hoy.  Un corte mudo (sin cierre) a mitad de escritura, no probado |

No probado en z/OS: el FORCE de un trabajo con una E/S retenida y el fin
de su espacio de direcciones con una E/S retenida (9, 10); el CANCEL
dentro de un EOV (3); la caida del servidor y el corte de red en una
escritura con el build de hoy (12, 13).  Respuesta adecuada para los
casos probados; debil todavia en esos.

**A.10 Dos productos delante de la misma palabra?**
No hay servicio de registro para IOCOM, al contrario que para las SVC.
IBM ve el problema desde su lado (HVT042E, SC27-9403-06, p. 595).  Si otro
producto llego antes, ETAPE no se activa (`ETAP713E`): seguro, pero no
conviven.  Esa negativa se ha visto en z/OS con la entrada de otra
version de ETAPE en la palabra, no con otro producto.  Si otro producto
llega despues, se encadena a ETAPE: el DEACTIVATE de ETAPE no restaura
nada (queda retenido, `ETAP540W`) y su bloque sigue en el camino hasta el
IPL.  Respuesta debil.  Previsto: una prueba con un segundo "front end"
trivial en los dos ordenes, y un mensaje propio para ese caso.  La
restriccion ya esta en la declaracion de soporte.

**A.11 Cuanto cuesta a la demas E/S del sistema?**
Un filtro de coste constante, antes de cualquier otra cosa.  Medido en
serie en el sistema de pruebas: unos 0,54 microsegundos por E/S de otro
dispositivo.  Respuesta adecuada para un sistema de pruebas y debil para
produccion.  Falta: la medida en un servidor IBM Z con carga de DASD, y
el camino de esa E/S descrito instruccion a instruccion.

**A.12 Integridad del sistema: es codigo en clave 0 en el camino de toda
la E/S.**
IBM define la integridad del sistema en z/OS MVS Authorized Assembler
Services Guide, SA23-1371-60, cap. 21.  La pregunta de fondo es si ETAPE,
que ejecuta el programa de canal, aplica la proteccion del canal.  La
prueba de 3.7 dice que si: un programa sin autorizacion no lee ni escribe
por una cinta de ETAPE almacenamiento que su clave no le deja, directo o
por IDAW.  Los demas puntos, con lo que hace el codigo (modulo y
etiqueta) y lo que no hace:

**1. Lo que llega de la red.**

- z/OS es siempre el cliente: ETAPESRV abre cada conexion con el servidor
  de cintas (ETAPETCP, TCP2OPEN: `EZASMI TYPE=CONNECT`) y no escucha en
  ningun puerto (el codigo no tiene LISTEN, BIND ni ACCEPT).  El servidor
  solo contesta a la peticion pendiente de cada sesion; no puede mandar
  ordenes.
- La cabecera de cada respuesta se comprueba al llegar, antes de leer el
  cuerpo (ETAPETCP, TC2NEED): la marca `ETP2`, la version 2, el indicador
  de respuesta, un estado de 0 a 6, una longitud de como mucho 16 MiB que
  quepa en el buffer, y la unidad, la sesion, el numero de peticion, el
  montaje y la orden de la peticion pendiente.  La trama entera se
  comprueba otra vez (TCPV2CHK), y el texto de un error solo puede ser
  ASCII de 7 bits de como mucho 256 bytes.
- El cuerpo se comprueba por orden, entero, antes de guardar nada: el
  montaje, exactamente 24 bytes con el VOLSER y el modo pedidos, el
  VOLSER solo de A-Z y 0-9, solo indicadores conocidos y cuentas
  coherentes (TC2META); la confirmacion de una escritura, la base y la
  cuenta del lote enviado (TC2BACK); un lote de lectura, la base y el
  total del montaje, como mucho las entradas pedidas, cada una un bloque
  de 1 a 65.535 bytes (262.144 en una 3590 que lo negocio) o una marca de
  cinta, todo dentro del cuerpo y de la ventana pedida (TC2WIND).  Un
  bloque comprimido se expande con DFLTCC y tiene que dar exactamente su
  longitud y su Adler-32 (W2XPND).
- Lo que no pasa una comprobacion no se usa: la sesion se da por fallida
  (TC2FAIL) y la E/S que la esperaba sigue el camino de una conexion
  perdida (A.9, casos 11 a 13; un montaje en curso acaba con su error,
  S413).
- Los datos de un bloque solo van al area que nombra el programa de canal:
  ETAPCHN los copia hasta la cuenta de la CCW (lo que sobra es longitud
  incorrecta, como en un canal: CHNIL) y con la clave del programa
  (CHSKF; la prueba de 3.7).  Un bloque que no esta entero en el area de
  la unidad acaba con ERA 47 (CHSMED).
- ETAPESRV solo manda las ordenes de su lista (ETAPETCP, TC2EXEC rechaza
  cualquier otra), y una respuesta tiene que repetir la orden de su
  peticion: no hay ordenes desconocidas del servidor que tratar.
- DFSMSrmm: el servidor decide los pasos de RMM de los volumenes que
  retiene, pero nunca manda texto: un verbo de una tabla fija de diez y
  un VOLSER de A-Z y 0-9; la STC arma la orden con su propia plantilla y
  la da por EDGXCI (ETAPEMN, ETAPRMX).  **No se hace:** comprobar que ese
  VOLSER es de una libreria de ETAPE.  Lo limita la autorizacion de
  DFSMSrmm del usuario de la STC, que no esta medida (punto 2).
- **Sin cifrado ni autenticacion por defecto.**  ETP2 viaja en claro y z/OS
  no autentica al servidor: confia en lo que contesta en
  `SERVERIP:SERVERPORT`.  El servidor puede limitar, por sistema, de que
  direcciones acepta una sesion (ETAPE_ADMIN_GUIDE.md 4.5.1); eso protege
  al servidor, no a z/OS, y no distingue nada detras de un NAT o un rele.
  Con TLS de AT-TLS (4.5.2) se autentican los dos y ETP2 va cifrado.  Sin
  el, un segmento de red solo entre z/OS y el servidor.

**2. Quien puede dar las ordenes del operador.**

- Llegan como MODIFY y STOP de la STC, por la cadena de CIB de z/OS
  (EXTRACT y QEDIT; ETAPEMN, CHKCIBR).  Quien puede darlas lo decide
  z/OS: con RACF, los perfiles de OPERCMDS
  `MVS.MODIFY.STC.ETAPESRV.ETAPESRV` y `MVS.STOP.STC.ETAPESRV.ETAPESRV`
  (acceso UPDATE); sin perfil, la autoridad SYS de la consola (z/OS MVS
  System Commands, SA38-0666-60, cap. 3, tablas 10 y 11).
- ETAPE no comprueba nada mas: ni el usuario ni la consola (no llama a
  RACROUTE).  Solo la forma: el texto exacto de la orden y que `UNIT=` sea
  una unidad suya (ETAPETCP, TC2ETXT y TDUNPR; `ETAP080W`, `ETAP543W`,
  `ETAP492W`).
- `SCRVOL,VOL=` es la orden interna con la que la salida de DFSMSrmm
  (ETAPUX20) y el programa SCRDELTA (ETAPSCRD) avisan por MGCRE de un
  volumen vuelto a scratch.  ETAPE comprueba su forma, no su origen: quien
  pueda dar MODIFY a ETAPESRV puede marcar como scratch en el servidor un
  volumen de sus librerias (el servidor ignora el aviso de uno montado o
  recien escrito), y el servidor recupera despues su espacio, tras un
  plazo de gracia y una cuarentena (ETAPE_ADMIN_GUIDE.md 6.3).  El perfil
  de MODIFY debe ser solo de quien opera las cintas.
- Las ordenes `TEST,...` de laboratorio solo actuan con `TESTULDW` en la
  ETAPECFG del ultimo ACTIVATE (ETAPETCP, TDTSTGT); sin ella contestan
  `ETAP080W UNKNOWN COMMAND` (probado en z/OS el 18-11-2026), y con ella el
  ACTIVATE avisa (`ETAP479W TESTULDW: LAB PROBE ACTIVE`).  Por eso
  ETAPECFG, como la biblioteca de carga APF, se protege contra escritura.
- La STC corre en estado supervisor y clave 0 desde que arranca (ETAPEMN,
  `MODESET KEY=ZERO,MODE=SUP`), desde una biblioteca APF y sin entrada en
  la PPT.  **No esta medido** que autorizaciones de RACF necesita su
  usuario (DFSMSrmm por EDGXCI, el VARY por IEEVARYD, la orden `SCRVOL`
  por MGCRE, TCP/IP): nunca se ha probado con un usuario restringido
  (INSTALL.md 2.1).

**3. La clave y la proteccion del almacenamiento comun de ETAPE.**

ETAPE obtiene todo su almacenamiento comun desde la STC, en clave 0, y no
usa otra clave: en los subpools 227 a 231 y 241 la clave es la de la PSW
del que lo pide, y en IARV64 la del que llama si no se dice otra (z/OS MVS
Authorized Assembler Services Guide, SA23-1371-60, cap. 10, tablas 28 y
32; SA23-1373-60, cap. 35).

| Area | Que tiene | Donde (modulo, etiqueta) | Protegida contra lectura | Vida |
|---|---|---|---|---|
| ECT (40 KB) | La configuracion activa y el estado de ETAPE | Subpool 228, CSA fija (ETAPEINI, INIT) | No | Hasta el IPL; la reutiliza la STC siguiente |
| Tabla de E/S de las unidades (256 KB) | La copia del codigo que corre bajo IOS y el estado de cada unidad | Subpool 228 (ETAPSIOI, SIOINEW) | No | Se conserva; la reutiliza la STC siguiente |
| Bloque de paso (8 KB) | La entrada de IOCSSCQ y su filtro | Subpool 228, alineado a pagina (ETAPSIOI, SIOTRBN) | No | Hasta el IPL (3.5) |
| Copia de IFG019VM (13 KB) | El codigo que el bloque de paso, Post Status y el fin de la STC usan con las interrupciones cerradas: z/OS carga el modulo de las salidas en CSA paginable (subpool 241) | Subpool 228 (ETAPOCRG, OCERFIX) | No | Hasta el IPL; una por cada version distinta del modulo |
| Tabla de unidades | Cada unidad y su volumen montado | Subpool 228 (ETAPEDEV, DEVSCAN) | No | Se libera en el DEACTIVATE |
| Nucleo de canal | La copia de ETAPCHN y el area de cada unidad | Subpool 228 (ETAPEMN, MGRCHNI) | No | Se conserva; la reutiliza la STC siguiente del mismo build |
| Cache de datos (512 KB por unidad) | Los bloques de cinta que se leen y se escriben | IARV64 GETCOMMON, DREF, `FPROT=YES`, por encima de la barra (ETAPEMN, MGRC6GT) | Si | Se libera en el DEACTIVATE, o la libera la STC siguiente si la anterior murio |
| Registro de auditoria | Trabajo, paso, usuario y DSN de cada OPEN y CLOSE | Subpool 231, CSA paginable (ETAPEMN, MANEW) | Si | Hasta el IPL |
| Registro de areas | Lo que hay que liberar si la STC muere | Subpool 241, CSA paginable (ETAPEDEV, LDGENSR) | No | Hasta el IPL |
| Traza de diagnostico (solo con `SHADOW,ON`) | Los programas de canal y 16 bytes de sus datos | Subpool 227, CSA fija (ETAPEMN, MGRSHON) | Si | No se libera |

- Solo el codigo en clave 0 las puede cambiar.  Las que no estan
  protegidas contra lectura (subpools 228 y 241) las puede leer cualquier
  programa, que obtiene su direccion con IEANTRT (punto 4): son el estado
  y el codigo de ETAPE, los VOLSER montados y la direccion del servidor.
  Los datos de las cintas y el registro de auditoria estan protegidos
  contra lectura.  **No se hace:** proteger contra lectura todas las
  tablas.
- Un programa autorizado (estado supervisor o clave 0 a 7) puede
  cambiarlas, como cualquier almacenamiento de clave 0.  Las marcas y
  sumas de comprobacion de ETAPE (por ejemplo `ETAPECT2` en la ECT, la
  suma del codigo del nucleo de canal) detectan accidentes y versiones
  distintas, no codigo autorizado hostil.

**4. Las anclas name/token.**

| Nombre (16 bytes) | Token | Lo crea | Lo leen |
|---|---|---|---|
| `ZETECT` y la version de la ECT | La ECT | ETAPEINI (INITNTK, INITNCR) | ETAPESRV, IFG019VM (OCMECT), ETAPUX20, ETAPSCRD |
| `ZETAPEGN` | La ECT y su version: una generacion de ECT por IPL | ETAPEINI (INITGEN) | ETAPEINI; ETAPESRV al arrancar, mientras no hay `ZETECT` |
| `ZETCHN`, la version, la longitud y la suma del codigo | El nucleo de canal | ETAPEMN (MGRCHNI) | ETAPEMN |
| `ZETLDGR1` | El registro de areas | ETAPEDEV (LDGENSR) | ETAPEDEV |

- Los cuatro son de nivel sistema (`IEANT_SYSTEM_LEVEL`) y persistentes
  (`IEANT_PERSIST`): duran mas que la STC, para que la siguiente encuentre
  lo de la anterior, y desaparecen con el IPL (SA23-1371-60, cap. 14).
  Los crea la STC, en su tarea, en estado supervisor y clave 0.  ETAPE no
  los borra nunca (no usa IEANTDL).
- Solo un programa autorizado (estado supervisor o clave 0 a 7) puede
  crear un par de nivel sistema (IEANTCR devuelve X'10' si no:
  SA23-1373-60, cap. 47, tabla 54), y cualquier programa, autorizado o
  no, puede leer su token (SA23-1371-60, cap. 14, tabla 36).  Un programa
  sin autorizacion no puede poner un par con esos nombres; si puede saber
  donde estan las tablas (punto 3).
- Los lectores de fuera de la STC comprueban la marca `ETAPECT2` y la
  version de la ECT antes de usarla (IFG019VM, ETAPUX20, ETAPSCRD); dentro
  de la STC lo comprueba el INIT de cada ACTIVATE (ETAPEINI, INITCHK).
- Si otro programa creo antes uno de esos nombres: con `ZETECT` o
  `ZETAPEGN`, si el token no lleva a una ECT de esta version y de este
  dueno, ETAPE no se activa y no escribe nada (`ETAP568E` o `ETAP428E`;
  ETAPEINI, INIT).  Con `ZETCHN`, si la marca o la suma del codigo no
  coinciden, ETAPE toma otra area para ese arranque sin tocar la ajena
  (MGRCHNI).  Con `ZETLDGR1`, si el area no lleva la marca del registro
  de ETAPE, ETAPE no la toca: usa un registro solo para ese arranque, sin
  ancla, y lo dice (`ETAP718W`; ETAPEDEV, LDGENSR).  Solo un area con su
  marca y una suma que no cuadra se toma como danada y se rehace.
- **Los nombres.**  IBM pide no usar nombres que empiecen por A a I ni por
  X'00' (SA23-1373-60, cap. 47, p. 587).  Los cuatro lo cumplen.  Los
  builds anteriores usaban `ETPECT`, `ETPCHN` y `ETPLDGR1`, que empiezan
  por E.  En un sistema que arranco con uno de ellos y se actualiza sin
  IPL, esos tres pares siguen hasta el siguiente IPL: ETAPE no los borra,
  porque una copia anterior de `IFG019VM` o de `ETAPUX20` aun cargada, o
  una vuelta atras, encuentran la ECT por ellos.  El primer ACTIVATE del
  build nuevo toma la ECT por `ZETAPEGN` y crea `ZETECT` (`ETAP567I`),
  adopta con el nombre nuevo el registro de areas de `ETPLDGR1`
  (`ETAP743I`) y crea un nucleo de canal nuevo (unos 3,1 MB de ECSA
  fija, una vez por sistema hasta el IPL).  Mientras el area de
  `ETPLDGR1` sea el registro de ETAPE, ETAPE sigue consultando ese
  nombre, solo para leerlo, para que los dos builds liberen por el mismo
  registro: si los dos nombres llevan a registros distintos (una vuelta
  atras despues de un IPL con el build nuevo), usa el del nombre
  anterior y lo dice (`ETAP744W`).  Una consulta que no responde ni
  encontrado ni no encontrado, tampoco al repetirla (SA23-1373-60, cap.
  49, tabla 56, RC 40), da un registro solo de ese arranque: no libera
  nada de una instancia anterior y no crea ningun par (`ETAP745W`).

Respuesta adecuada como declaracion: dice que se hace y que no.  Siguen
abiertos: ETP2 sin cifrar ni autenticar por defecto (se puede encender TLS con
AT-TLS, y su parte de z/OS aun no esta probada), las
autorizaciones de RACF de la STC sin medir, los pasos de RMM sin
comprobar que el volumen es de ETAPE, y, mientras se pueda volver a un
build anterior, la consulta de solo lectura del nombre anterior
`ETPLDGR1`.

**A.13 Cual es la declaracion de soporte?**
La de la seccion 4.

## Apendice B. Publicaciones de IBM citadas

| Publicacion | Numero |
|---|---|
| z/OS MVS Data Areas, vols. 1 a 4 | GA32-0935-60, GA32-0936-60, GA32-0937-60, GA32-0938-60 |
| z/OS MVS Programming: Authorized Assembler Services Guide | SA23-1371-60 |
| z/OS MVS Programming: Authorized Assembler Services Reference, vols. 1 a 4 | SA23-1372-60, SA23-1373-60, SA23-1374-60, SA23-1375-60 |
| z/OS MVS Programming: Assembler Services Reference, vols. 1 y 2 | SA23-1369-60, SA23-1370-60 |
| z/OS DFSMSdfp Advanced Services | SC23-6861-60 |
| z/OS DFSMS Installation Exits | SC23-6850-60 |
| z/OS DFSMSrmm Implementation and Customization Guide | SC23-6874-60 |
| z/OS DFSMSrmm Application Programming Interface | SC23-6872-60 |
| z/OS DFSMS OAM Planning, Installation, and Storage Administration Guide for Tape Libraries | SC23-6867-60 |
| z/OS Communications Server: IP Sockets Application Programming Interface Guide and Reference | SC27-3660-60 |
| z/OS MVS System Commands | SA38-0666-60 |
| z/OS MVS Installation Exits | SA23-1381-60 |
| z/OS MVS Device Validation Support | SA38-0697-60 |
| IBM Cloud Tape Connector for z/OS V2.1 User's Guide | SC27-9403-06 |
| APAR OA57022 y OA60027 | IBM Support |
