# Emuframe Tape Server (ETAPE): instalacion

Como instalar ETAPE en z/OS 3.1 o 3.2 y en la maquina del servidor de
cintas, como actualizarlo (seccion 7) y como copiarlo y restaurarlo
(seccion 8).  La parte de z/OS se publica solo como binario: una biblioteca de
carga en un fichero TSO TRANSMIT (XMIT) de cada release.  La configuracion
y la operacion diaria estan en `ETAPE_ADMIN_GUIDE.md`; lo que ETAPE usa de
z/OS, por que y con que salvaguardas, en `ETAPE_ZOS_INTERFACES.md`; los
limites conocidos de la beta, en `ETAPE_BETA_LIMITS.md`; los mensajes, en
`ETAPE_MESSAGES.md`.  En los nombres de data set, `hlq` es el calificador
alto de la instalacion; los ficheros de muestra usan `HLQ.ETAPE.*`:
cambiar `HLQ` por el de la instalacion (el instalador usa `SYS2` por
defecto).

> **Aviso.**  ETAPE es un proyecto de laboratorio, de investigacion y
> aprendizaje, no un producto empresarial ni comercial.  Se entrega **TAL
> CUAL ("AS IS")**, sin garantia y **sin soporte de ningun tipo**.  La
> parte de z/OS corre autorizada, en la clave de almacenamiento 0 y en el
> camino de E/S del sistema, y por defecto solo se activa en IBM Z
> Development and Test Environment o en un entorno equivalente que z/OS
> identifique como tipo de maquina 1090.  Quien lo
> instala y lo usa asume todo el riesgo y la responsabilidad: probarlo
> antes en un sistema de pruebas aislado, sus copias de seguridad y los
> sistemas donde lo pone.  Emuframe no se hace responsable de ningun mal
> funcionamiento ni de ningun dano o perjuicio que pueda causar su
> instalacion o su uso (perdida de datos, de disponibilidad o de
> cualquier otro tipo), tampoco con `EMULATOR=NO`, que no tiene soporte
> en la beta.  Las condiciones completas estan en `LICENSE` (apartados 7
> a 9; traduccion en `LICENCIA.md`).

English: `INSTALL.en.md`.

Probado en IBM Z Development and Test Environment.

## Instalacion rapida

Para empezar con lo minimo: una libreria stand-alone y el servidor de
cintas como servicio en Linux o en Windows.  Stand-alone quiere decir sin
libreria de SMS ni OAM: el servidor es el catalogo de sus volumenes.  En
z/OS hace falta, aun asi, un esoterico para sus unidades que las ACS de SMS
dejen sin clase de almacenamiento y, con DFSMSrmm, una regla que ignore sus
volumenes (seccion 2.1).  `tools/etape_setup.py` instala el servidor y
escribe la parte de z/OS; lo que hace, y como hacerlo a mano, esta en las
secciones 2 a 6.

1. En la maquina del servidor, con Python 3.11 o posterior (en Windows,
   instalado para todos los usuarios), copiar el repositorio (en Linux,
   por ejemplo, en `/opt/etape`) y, como root o en un PowerShell como
   administrador, desde esa carpeta (en Linux la orden suele ser
   `python3`):

   ```
   python tools/etape_setup.py
   ```

   Pregunta lo justo, cada cosa con su valor por defecto (Intro lo toma):
   el tipo de libreria (`standalone`), el tipo de unidad (3490E), el rango
   de unidades (0D00-0D0F), el esoterico de z/OS de esas unidades
   (`ETAPESA`: el `UNIT=` de los trabajos), el nombre de la libreria
   (LIBSA), el primer volumen y cuantos (SE0000 y 50), la capacidad del
   cartucho (la de IBM), la carpeta de datos (`/srv/etape`; en Windows
   `%ProgramData%\ETAPE`), la direccion por la que z/OS llega a esta
   maquina (la suya) y su puerto (3490), el nombre del sistema z/OS (su
   `SYSNAME`, por ejemplo SYSA; sin valor por defecto) y las direcciones o
   redes IPv4 desde las que conecta z/OS (con comas), los nombres de z/OS
   (`SYS2.ETAPE.*`, `SYS1.PROCLIB` y `SYS1.PARMLIB`), el usuario
   administrador, con su contrasena dos veces, y si crea tambien un usuario
   para trabajar con cintas (por defecto si: `operador`, o `operator` en
   una instalacion en ingles, con los roles `operador` y
   `admin-librerias`, y su contrasena dos veces; ese usuario la cambia en su
   primera entrada).  Y tres cosas que
   protegen las cintas desde el primer dia: si se repasan todas las del
   disco cada 30 dias (si; a 20 MB por segundo como mucho), a los cuantos
   dias **borra el servidor** lo que deja en cuarentena, las imagenes de
   las cintas reemplazadas o devueltas a scratch (30; nunca menos de 7; 0,
   no borra nunca y el disco se vigila a mano), y adonde enviar los avisos
   (en blanco: a ningun sitio, y los ensena la web).  Las tres van a la
   configuracion y se cambian despues (`ETAPE_ADMIN_GUIDE.md`, 4.2, 6.3, 6.5
   y 8.3).  `--dry-run` ensena lo que haria sin escribir nada.
2. El instalador hace la carpeta de datos con la configuracion
   (`ETAPE_ADMIN_GUIDE.md`, 4.2), los volumenes scratch y los usuarios: el
   administrador (`admin-seguridad`: gestiona usuarios y no toca cintas),
   el de operacion si se pidio (`operador` y `admin-librerias`: el que
   trabaja en la web con las librerias y las cintas) y el de las
   herramientas, `etape-tools` (`operador` y `admin-librerias`, sin
   contrasena de uso: entra solo con su clave de servicio, en el fichero
   del token, `ETAPE_ADMIN_GUIDE.md`, 7.4; no desactivarlo ni revocar su
   clave: las herramientas del servidor dejarian de funcionar).  Escribe
   los ficheros de z/OS en la carpeta `zos` de los datos (abajo); instala
   el servicio (5.1 o 5.3), guarda en la configuracion la orden que lo
   reinicia (`service.restart`: la web la da al aplicar un cambio), lo
   arranca y espera a que este listo (`/api/v1/ready`).  Sin root ni
   administrador da las ordenes para hacerlo a mano.  Nunca cambia una
   instalacion que ya existe.  El resumen del final da la web, los
   usuarios, la orden del tunel SSH para abrir la web desde otro equipo
   (punto 7) y la del reinicio del servicio.

   La configuracion nombra ese sistema z/OS (`systems`, y `SYSTEM=` en el
   ETAPECFG que escribe) y, con sus direcciones, rechaza una conexion desde
   cualquier otra (`ETAPE_ADMIN_GUIDE.md`, 4.5.1).  En Windows, con el
   servicio, la regla del cortafuegos para el puerto de ETP2 solo deja
   entrar desde esas direcciones; el plan que ensena antes de hacer nada la
   lista.  En Linux, y en Windows sin el servicio, la regla la pone el
   administrador: `NEXT_STEPS.txt` (apartado B) trae las ordenes de
   firewalld, ufw y netsh ya rellenas con el puerto y esas direcciones
   (seccion 2.2).  ETP2 no tiene autenticacion propia: **sin direcciones,
   cualquier maquina que llegue al puerto puede montar, leer, escribir y
   devolver a scratch las cintas**; el instalador lo avisa, y entonces no
   hace ninguna regla del cortafuegos.

   Los ficheros de `zos`, en ASCII (pasarlos a z/OS en modo texto):

   | Fichero | Que es |
   |---|---|
   | `ETAPEINS.jcl` | El trabajo de instalacion: recibe la biblioteca y escribe ETAPECFG, el procedimiento ETAPESRV y el miembro PROGxx |
   | `ETAPECFG.txt` | El ETAPECFG que escribe ese trabajo, para leerlo antes |
   | `PROGET.txt` | El miembro PROGxx que escribe ese trabajo (la APF y las salidas) |
   | `NEXT_STEPS.txt` | Lo que queda, en el idioma de la instalacion: lo de z/OS antes del trabajo (A), el cortafuegos de esta maquina (B), el trabajo y lo de despues (C), donde mirar los mensajes (D), que hacer si z/OS no conecta (E), la primera prueba (F) y la web desde otro equipo (G) |
   | `HCD_EXAMPLE.txt` | Las sentencias de HCD de sus unidades: una unidad de control por unidad, las unidades y el esoterico (seccion 2.1) |
   | `DEVMAP_EXAMPLE.txt` | Las lineas del mapa de dispositivos de IBM Z Development and Test Environment para esas unidades: su subcanal |
   | `ETAPTEST.jcl` | El primer trabajo: escribe y lee una cinta scratch de cada libreria en su esoterico (seccion 6) |
3. En z/OS, antes del trabajo, lo que el instalador lista al final y no
   hace (`NEXT_STEPS.txt`, A): las unidades en el IODF (seccion 2.1,
   `HCD_EXAMPLE.txt`) y, en IBM Z Development and Test Environment, en su
   mapa de dispositivos (`DEVMAP_EXAMPLE.txt`); el esoterico sin clase de
   almacenamiento en las ACS de SMS; y que DFSMSrmm ignore los volumenes
   (`OPENRULE VOLUME(SE*) TYPE(NORMM) OUTPUT(IGNORE)` en EDGRMMxx, que vale
   con `F DFRMM,M=xx`).  **Las unidades nuevas suelen pedir un IPL con el
   IODF nuevo** (en IBM Z Development and Test Environment, ademas
   reiniciar el entorno con el mapa de dispositivos nuevo): es el paso mas
   largo de la instalacion, empezarlo el primer dia.
4. Subir `etape-zos-0.1.10.xmit` en binario a `SYS2.ETAPE.XMIT` (seccion 3)
   y lanzar `ETAPEINS.jcl`, de la carpeta `zos` de los datos: recibe la
   biblioteca y escribe ETAPECFG, el procedimiento ETAPESRV y el miembro
   PROGET (la APF y las salidas).  Todos sus pasos, RC 0.  Es para una
   primera instalacion: con un ETAPESRV activo (una segunda vez), antes
   `F ETAPESRV,DEACTIVATE` y `P ETAPESRV` (la STC tiene
   `SYS2.ETAPE.CONFIG`); RECEIVE hace una biblioteca nueva, y una version
   nueva va a una biblioteca nueva (seccion 7).
5. `SET PROG=ET` (la primera vez z/OS dice que `IFG019VM` no esta en
   OCE_FILESTART ni en OCE_FILEEND, y con una libreria de RMM que
   `ETAPUX20` no esta en EDG_EXIT200: son las lineas DELETE que hacen el
   miembro repetible; es lo normal), `S ETAPESRV` (`ETAP005I`) y
   `F ETAPESRV,ACTIVATE` (`ETAP014I` y, el ultimo, `ETAP010I`).  Casi
   todos los mensajes de ETAPE salen solo por la ruta 11: verlos en SYSLOG
   u OPERLOG (el LOG de SDSF).  Si el ACTIVATE falla o z/OS no conecta, la
   tabla de la seccion 6.1 (`NEXT_STEPS.txt`, E).
6. El primer trabajo: `ETAPTEST.jcl`, de la misma carpeta (seccion 6),
   con todos sus pasos RC 0.
7. La pagina Puesta en marcha de la web (`http://127.0.0.1:3495/ui/`, con
   el usuario administrador o el de operacion) comprueba el resto.  La web
   solo escucha en la maquina del servidor.  Desde el PC del
   administrador (un servidor Linux no suele tener navegador), por un
   tunel SSH, que el resumen del instalador y `NEXT_STEPS.txt` dan ya
   rellenos:

   ```
   ssh -L 3495:127.0.0.1:3495 usuario@servidor
   ```

   y en el navegador de ese PC, `http://127.0.0.1:3495/ui/` mientras el
   tunel este abierto.  Abrir la web a la red, con TLS, en el servicio
   instalado: seccion 5.1 (Windows, 5.3).

Una libreria de SMS y DFSMSrmm: al preguntar el modo, `library`; el
instalador pide su LIBRARY-ID, sus pools scratch, su MEDIANAME y su
esoterico (`ETAPESMS`) y lista lo que z/OS necesita para ella (seccion
2.1).  Despues del primer ACTIVATE, los trabajos `SCRDALOC` (una vez) y
`SCRFULL` dicen al servidor cuales de sus volumenes son scratch
(`NEXT_STEPS.txt`, C; seccion 4, punto 4).  Su rango es de 32 unidades como
mucho, las de una MTL (IEA437I): con mas, varias librerias.

### Sin preguntas

`python tools/etape_setup.py --answers RESPUESTAS.json` toma todas las
respuestas de un fichero JSON y no pregunta nada; la que falta es un error
que la nombra.  Las contrasenas nunca van en ese fichero: en otro, nombrado
en `password_file` (de `admin` y de `operator`), o en la entrada con
`--password-stdin` (la del administrador en la primera linea y, con
`operator`, la suya en la segunda).  Ni el plan ni el resumen ni el
registro de respuestas las ensenan.
`--no-service` no instala el servicio.  `--lang es` o `--lang en` elige el
idioma de las preguntas, de los mensajes y de `NEXT_STEPS.txt` (gana a
`language` del fichero; sin ninguno de los dos, el del sistema).  El
ejemplo es `deploy/setup-answers.example.json`; las respuestas de cada instalacion
(sin la contrasena, ni un webhook de los avisos cuya direccion lleve una ruta:
puede ser un secreto) quedan en `setup-answers.json` de su carpeta de datos,
para repetirla en otra maquina (una carpeta de datos que ya tiene uno se
rechaza: ese registro nunca se escribe encima).

| Clave | Que es |
|---|---|
| `language` | `es` o `en` (opcional; si no, el idioma del sistema) |
| `data_folder` | La carpeta de datos: la configuracion `etape.json`, una carpeta por libreria, `logs` y `zos` |
| `port` | El puerto de ETP2, el `SERVERPORT` de ETAPECFG (3490) |
| `api_port` | El de la API y la web, en 127.0.0.1 (opcional, 3495) |
| `service` | `true`: instalar y arrancar el servicio si la maquina lo permite (y, si queda instalado, guardar en la configuracion su orden de reinicio, `service.restart`) |
| `firewall` | Windows, con el servicio: una regla del cortafuegos que solo deja entrar al puerto de ETP2 desde `zos.addresses` (opcional: por defecto `true` con direcciones y `false` sin ellas; `true` sin direcciones lo abre a cualquier direccion).  Una regla con ese nombre que ya existe no se cambia (el instalador dice que se compruebe) |
| `libraries` | De 1 a 8 librerias, hasta 256 unidades entre todas.  Cada una: `name`, `mode` (`standalone` o `library`), `drive_type` (`3480`, `3490E` o `3590`), `units` (`LLLL-HHHH`, nunca la 0600; en `library`, 32 unidades como mucho), `esoteric` (opcional: el esoterico de z/OS de sus unidades, 1-8 de A-Z 0-9 @ # $ con una letra o @ # $ primero, distinto en cada libreria; por defecto `ETAPESA` en stand-alone y `ETAPESMS` en `library`, y `ETAPESA2`, `ETAPESM2`... en las siguientes), `first_volume` y `volumes` (el primer VOLSER y cuantos), `media` (opcional: `CST` o `ECCST` en 3490E, `HPCT` o `EHPCT` en 3590) y `capacity_mb` (`null`: la de IBM; 0: sin limite).  En `library`, ademas `library_id` (el de su MTL), `scrpool` (de 1 a 4 grupos de almacenamiento, con comas) y `medianame` |
| `admin` | `name`, el primer usuario (no `etape-tools`, el de las herramientas); `roles` (opcional, con `admin-seguridad`); `password_file`, el fichero con su contrasena en la primera linea |
| `operator` | Opcional (sin el no se crea): el usuario para trabajar con cintas.  `name` (distinto del de `admin` y de `etape-tools`); `roles` (opcional: `operador` y `admin-librerias`); `password_file`, el fichero con su contrasena en la primera linea |
| `image_scrub` | Opcional (sin el, o `null`: apagado): el repaso periodico de las cintas, `{"days": 30, "mb_per_second": 20}`, como en la configuracion del servidor (`ETAPE_ADMIN_GUIDE.md`, 4.2 y 6.5) |
| `quarantine_days` | Opcional (sin el, `null` o 0: el servidor no la borra nunca): los dias, 7 o mas, tras los que el servidor **borra** lo que dejo en cuarentena.  Es el `quarantine_days` de `scratch_reclaim` de la configuracion, que admite tambien menos de 7 |
| `alerts` | Opcional (sin el, o `null`: a ningun sitio): adonde van los avisos, como en la configuracion del servidor: `{"destinations": [{"name": "operations", "type": "webhook", "secrets_file": "alerts.json"}]}` (`ETAPE_ADMIN_GUIDE.md`, 8.3).  Una direccion con un secreto va en ese fichero, nunca aqui |
| `zos` | `hlq` (los data sets `hlq.ETAPE.*`), `proclib`, `parmlib`, `prog_suffix` (opcional, `ET`: el miembro PROGET), `loadlib_volume` (en blanco: SMS), `server_ip` (`auto`: la direccion de esta maquina), `sysname` (el nombre del sistema z/OS, su `SYSNAME`: el `systems` del servidor y el `SYSTEM=` de ETAPECFG), `addresses` (las direcciones o redes IPv4 desde las que conecta z/OS, una lista como `["192.0.2.21"]`; `[]`: cualquier maquina, con un aviso) y `jobcard` (opcional: las lineas de la tarjeta JOB, nunca con `PASSWORD=`: va a `ETAPTEST.jcl`, que la web ensena a todo usuario, y el instalador la rechaza) |

Codigos de salida: 0 hecho; 1 rechazado o fallido (una linea dice por
que); 2 una respuesta que falta o no vale.

## 1. Piezas

| Pieza | Donde se publica | Destino |
|---|---|---|
| Biblioteca de carga de z/OS (los cuatro modulos de abajo) | `etape-zos-0.1.10.xmit`, en la release de GitHub de la version | `hlq.ETAPE.LOADLIB`, autorizada APF |
| Procedimiento de la STC | `ETAPESRV_PROC.jcl` | una PROCLIB, miembro `ETAPESRV` |
| Configuracion (muestra comentada) | `ETAPECFG.cfg` | `hlq.ETAPE.CONFIG(ETAPECFG)` |
| Trabajos de scratch | `EXPROC.jcl`, `SCRDELTA.jcl`, `SCRDALOC.jcl`, `SCRFULL.jcl` | `hlq.ETAPE.JCL` |
| Servidor de cintas | `python_server/` (ficheros Python, solo la biblioteca estandar de Python 3.11 o posterior) | fuera de z/OS |
| Web de administracion | `web/dist` (ya construida) | fuera de z/OS (la sirve el servidor) |
| Herramientas del operador | `tools/etape_users.py`, `tools/etape_standalone.py`, `tools/etape_health.py` (sonda de salud), `tools/etape_diag.py` (paquete de diagnostico), `tools/etape_storage.py` (prueba una carpeta antes de que guarde cintas), `tools/etape_cloud.py` (las copias en la nube), `tools/etape_drain.py` (reinicia el servidor sin hacer fallar un trabajo), `tools/etape_journals.py` (los meses antiguos de los diarios), `tools/etape_backup.py` (la copia de seguridad, seccion 8) | la maquina del servidor |
| Instalador | `tools/etape_setup.py` (con `tools/etape_zosgen.py`, la parte de z/OS) y `deploy/setup-answers.example.json` | la maquina del servidor (Instalacion rapida) |
| Servidor MCP, para un asistente de IA (opcional) | `tools/etape_mcp.py` | el PC de quien usa el asistente (`ETAPE_ADMIN_GUIDE.md`, 7.8) |
| Descripcion de la API (OpenAPI 3.1) | `docs/etape-openapi.json` | quien escribe un programa que la llama (`ETAPE_ADMIN_GUIDE.md`, 7.7) |
| Contenedor | `docker/Dockerfile` | Docker (seccion 5.2) |
| Servicio | `deploy/systemd/etape-server.service`, `deploy/windows/` | Linux con systemd (5.1) o Windows (5.3) |

Los cuatro modulos del XMIT, en una biblioteca PDS de carga (RECFM=U):

| Modulo | Atributos | Que es |
|---|---|---|
| `ETAPESRV` | AC 1 | La tarea iniciada |
| `IFG019VM` | RENT, REUS, AC 1 | La salida OCE (VOLUMEMOUNT, FILESTART, FILEEND) |
| `ETAPUX20` | RENT, REUS | La salida `EDG_EXIT200` de DFSMSrmm |
| `ETAPSCRD` | AC 1 | El programa de los trabajos de scratch (el ultimo paso de `SCRDELTA` y `SCRFULL`) |

El repositorio publico no tiene fuentes HLASM ni JCL de build: la parte de
z/OS es solo el XMIT de cada release.

## 2. Requisitos

### 2.1 z/OS

- **z/OS 3.1 o 3.2.**  El ACTIVATE comprueba la version (ECVTPSEQ) y en
  cualquier otra, una mod level nueva incluida, se niega a arrancar
  (`ETAP565E`), sin tocar nada de IOS; no hay forma de saltarselo
  (`ETAPE_ZOS_INTERFACES.md`, 3.1).  La 3.2 esta validada por sus macros
  y sus campos (`ETAPE_ZOS_INTERFACES.md`, 3.2 y 3.3) y en un sistema
  z/OS 3.2, donde pasan el juego de regresion de 3.2 (7 trabajos) y la
  recuperacion sin IPL de trabajos pillados (CANCEL, `FAIL,UNIT=`,
  DEACTIVATE con unidades asignadas y la reutilizacion de las unidades).
- **Tipo de maquina 1090 (la beta), por defecto.**  El binario de la beta
  solo se activa en IBM Z Development and Test Environment o en un
  entorno equivalente que z/OS identifique como tipo 1090: el ACTIVATE
  pregunta el tipo de maquina al servicio `CSRSI` de z/OS y en cualquier
  otro dice `ETAP716E MACHINE TYPE tttt NOT ALLOWED FOR THIS BUILD -
  ACTIVATE REJECTED`, sin tocar nada de IOS.  Con `S ETAPESRV,DEBUG=YES`,
  `ETAP717I MACHINE TYPE 1090 ALLOWED`.  `EMULATOR=NO` en ETAPECFG quita
  esa comprobacion, sin soporte en la beta y por cuenta y riesgo de quien
  lo use (seccion 2.3).
- **Gancho de STARTIO.**  Mientras esta activo, ETAPE sustituye el vector
  IOCSSCQ de IOS (no es una interfaz de programacion de IBM), y solo si
  guarda el IOSVSSCQ de IBM: si otro producto lo cambio, el ACTIVATE se
  niega (`ETAP713E ANOTHER STARTIO HOOK`).  Las E/S de sus unidades
  entran por un bloque de paso de 8 KB (dos paginas) de CSA que
  queda hasta el IPL (`ETAP569I` al crearlo); un bloque sirve 128 ACTIVATE
  y se reutiliza mientras no cambien el build ni los rangos de unidades.
  Con mas de 128 bloques (1 MB) sale `ETAP573W`: planificar un IPL.  El
  codigo de `IFG019VM` que usan esas E/S corre en una copia de 13 KB en CSA
  fija, que hace el ACTIVATE y que queda tambien hasta el IPL: la que carga
  z/OS para las salidas es paginable.  Por que este punto, que usa ETAPE de z/OS y con que salvaguardas:
  `ETAPE_ZOS_INTERFACES.md` (en ingles, `ETAPE_ZOS_INTERFACES.en.md`).
- **Unos 4 MB de ECSA hasta el IPL**, que toma el primer ACTIVATE: 3,1 MB, fija,
  para el nucleo de canal (sin ella el ACTIVATE se rechaza: `ETAP333E`) y 1 MB
  para el anillo de la auditoria (sin ella se sirven las cintas, pero no se anotan
  sus OPEN ni sus CLOSE: `ETAP759W`).
- **Sin CVTUSER.**  ETAPE no lee ni escribe CVTUSER: sus tablas se
  anclan en los pares name/token de sistema `ZETECT` y `ZETAPEGN`,
  creados una vez por IPL (`ETAP567I`, `ETAP574I`); sus nombres, como
  los demas pares de ETAPE, empiezan por Z, fuera de los que IBM
  reserva (A a I).
- **Biblioteca de carga autorizada APF**: la que se recibe del XMIT
  (seccion 3.2).
- **Unidades en el IODF.**  Cada unidad de ETAPE es un UCB de cinta (3480,
  3490 o 3590) con **su propia unidad de control**, OFFLINE en el IPL:
  - en libreria: en una MTL (`MTL=YES`, su LIBRARY-ID y un LIBPORT-ID; una
    MTL admite 32 unidades, IEA437I, y el instalador rechaza un rango de
    mas), con un esoterico que las ACS de SMS llevan a esa libreria;
  - stand-alone: sin MTL, con un esoterico propio que las ACS dejan fuera
    de SMS (sin clase de almacenamiento).

  El instalador escribe en `zos/HCD_EXAMPLE.txt` las sentencias de
  configuracion de E/S de su rango para HCD (z/OS 3.1 HCD User's Guide,
  "Changing I/O configurations by editing data sets", o los mismos valores
  en los dialogos de HCD): por cada unidad, su unidad de control
  (`CNTLUNIT` con `PATH=**`: una unidad de control sin camino de canal; en
  IBM Z Development and Test Environment el subcanal lo da el mapa de
  dispositivos) y su `IODEVICE` (`OFFLINE=YES`, `DYNAMIC=YES`,
  `LOCANY=YES`; `FEATURE=COMPACT` en 3480 y 3490; en una MTL,
  `LIBRARY-ID`, `LIBPORT-ID` y `MTL` en `USERPRM`), y el esoterico de cada
  libreria (`UNITNAME`).  Son tres partes, cada una una entrada de HCD
  aparte, que se migran una detras de otra: las unidades de control y
  las unidades, sus parametros de z/OS y los esotericos, con las unidades
  otra vez delante (las primeras lineas del fichero dicen como).  En
  `zos/DEVMAP_EXAMPLE.txt`, un bloque del mapa
  de dispositivos de IBM Z Development and Test Environment por libreria;
  `NEXT_STEPS.txt` dice que valor poner en su `XX` (un CHPID propio y
  libre en ese mapa, uno por bloque).  El mapa se lee al arrancar el
  entorno.  **Las unidades nuevas suelen pedir un IPL con el IODF nuevo**
  (en IBM Z Development and Test Environment, ademas reiniciar el entorno
  con el mapa nuevo): es el paso mas largo de la instalacion, empezarlo el
  primer dia.
- **Un subcanal por unidad** en la configuracion de E/S del procesador (en
  el entorno de pruebas lo da su mapa de dispositivos; en una maquina real,
  sin probar: una CU `NOCHECK` en un CHPID que ya exista y sus unidades,
  con un ACTIVATE dinamico sin POR).  Sin subcanal la unidad no sirve
  (`ETAP517W` en el ACTIVATE).
- **DEVSUPxx `GREATER_253=YES`.**  Cada unidad de ETAPE es su propio
  subsistema de cinta y SMS, en una asignacion scratch, solo da a MVS los
  253 primeros de los grupos de almacenamiento elegidos (IGD21003I); con
  esta opcion, 506.  Se activa sin IPL con `SET DEVSUP=xx` (`D DEVSUP`) y se
  deja en IEASYSxx para el siguiente IPL.  Necesaria a partir de unas 250
  unidades en los grupos de una asignacion; recomendada siempre.
- **SMS, OAM y DFSMSrmm por libreria**: la libreria en ISMF con su
  LIBRARY-ID, un grupo de almacenamiento (es el pool scratch de
  `SCRPOOL=`; con dos medios en la libreria, un grupo y un VLPOOL por
  medio, los dos en `SCRPOOL=`), las ACS, el VLPOOL de RMM y los volumenes con `LOCATION` = la
  libreria y el `MEDIANAME` de ETAPECFG.  OAM y DFSMSrmm activos antes del
  ACTIVATE.
- **Unidades stand-alone**: sin libreria de SMS ni OAM, pero con dos
  ajustes en z/OS.  Las ACS de SMS: la de STORCLAS deja sin clase el
  esoterico de ETAPE y todo VOL=REF a un data set no SMS (traducir,
  validar y activar la configuracion de SMS).  Sin lo primero, el fichero
  nuevo acaba con IGD17045I o en disco; sin lo segundo, el segundo fichero de
  una cinta, con IGD305I.  Por ejemplo, el primer `WHEN` de la rutina:
  `WHEN (&UNIT = 'ETAPESA' OR &ANYVOL = 'REF=NS')`, con `SET &STORCLAS = ''`
  y `EXIT`.  DFSMSrmm, si esta: que
  ignore sus volumenes (por ejemplo `OPENRULE VOLUME(SA*) TYPE(NORMM)
  OUTPUT(IGNORE)` en EDGRMMxx para su prefijo; vale con `F DFRMM,M=xx`).
  Los trabajos nombran siempre ese esoterico en `UNIT=`, tambien al leer
  (`ETAPE_ADMIN_GUIDE.md`, 6.4).
- **JES2: tantos iniciadores como trabajos de cinta a la vez.**  Para mas
  de 64 unidades, `INITDEF PARTNUM` suficiente (por ejemplo 256: los 64
  primeros arrancan en el IPL y el resto con `$S I65-nnn` cuando hace
  falta).
- **IEASYSxx `MAXUSER`** para todos esos iniciadores mas el sistema y los
  TSO (el defecto, 255, se agota con 256 iniciadores; por ejemplo, 999).
  `CSCBLOC` con su defecto (ABOVE): ETAPESRV vive bajo la linea.
- **TCP/IP: buffer de envio de 1 MB.**  ETAPE pide `SO_SNDBUF` de 1 MB; el
  maximo por defecto de TCP/IP es 256 KB y con el la escritura cae a unos
  27 MB/s por unidad.  En el perfil de TCP/IP:
  `TCPCONFIG TCPMAXSENDBUFRSIZE 1048576`.  Sin cambiar el perfil, tras cada
  arranque de TCP/IP y antes de arrancar ETAPESRV:
  `V TCPIP,,OBEYFILE,DSN=hlq.ETAPE.OBEY` (un data set con esa sentencia;
  `TCPIP`, el nombre del procedimiento de TCP/IP).
- **MIH**: basta el valor de cinta del sistema (TAPE 03:00).  Una E/S que
  ETAPE retiene esperando al servidor no la ve el MIH, a proposito; se
  termina con `F ETAPESRV,FAIL,UNIT=`.
- **ETAPESRV no intercambiable**: la propia STC se hace no intercambiable
  al arrancar (`SYSEVENT TRANSWAP`, `ETAP527I`; `ETAP528W` si falla).  No
  hace falta entrada en la PPT.
- **Seguridad (RACF): por documentar.**  Las autorizaciones que necesita el
  usuario de la STC (DFSMSrmm por EDGXCI para los volumenes retenidos, el
  VARY de sus unidades por el servicio IEEVARYD, la orden
  `F ETAPESRV,SCRVOL` que la salida de RMM da por MGCRE) no
  estan medidas todavia: nunca se ha probado con un usuario restringido.
  Pendiente.  La STC no abre ninguna consola extendida: no hace falta
  ningun perfil `MVS.MCSOPER.*` para ella.

### 2.2 Maquina del servidor de cintas

- **Windows o Linux** (Linux probado en Ubuntu 24.04 bajo WSL2 contra
  z/OS: los tres tipos de unidad, EOV, la alta disponibilidad y hasta 512
  unidades a la vez; tambien en un contenedor Docker, seccion 5.2).  En
  Windows el servidor vigila como mucho 510 sesiones a la vez
  (`ETAPE_BETA_LIMITS.md`, 1).
  Las imagenes, en un disco local o en una carpeta de red
  (`ETAPE_ADMIN_GUIDE.md`, 4.3.2).  En Linux, un
  limite de ficheros abiertos de al menos dos por unidad mas 64: el
  servidor sube el limite blando al duro al arrancar y, si el duro no
  llega, no arranca y lo dice en una linea (`ulimit -Hn`, `LimitNOFILE=`
  de la unidad de systemd, `docker run --ulimit nofile=`).  Un
  usuario propio para el servidor: crea sus ficheros solo para ese
  usuario (umask 077: el token de la API, los usuarios y las cintas;
  `--umask 027` deja leer al grupo, para una cuenta de copias).
  En WSL2 con `networkingMode=Mirrored`, abrir el puerto tambien en
  el cortafuegos de Hyper-V (`New-NetFirewallHyperVRule`).
- **Python 3.11 o posterior** (la imagen de Docker lleva 3.14), sin
  paquetes externos: el servidor solo usa la biblioteca estandar.  Con
  muchas cintas a la vez y bloques comprimidos por z/OS, el limite del
  servidor puede ser un procesador.  La version de Python sin el cerrojo
  global (**3.14t**) lo quita sin cambiar nada en la configuracion: en un PC
  de pruebas con 16 unidades, 3,6 veces mas rapido al escribir y 2,6 al leer.
  Es una opcion, no lo recomendado: con pocas unidades no se gana nada, y con
  128 cada sincronizacion tardo mas.  Se instala al lado de la normal y se
  arranca el servidor con ella (`python3.14t`); en Windows, una regla del
  cortafuegos hecha para un programa tiene que nombrar `python3.14t.exe`.
- Disco para las imagenes de cinta de cada libreria (una carpeta por
  libreria) y su estado.
- Red con z/OS: ETAPESRV abre una conexion TCP por unidad mas una de
  control hacia `SERVERIP:SERVERPORT` de ETAPECFG.  El servidor tiene que
  escuchar en esa direccion (`--host`; por defecto solo 127.0.0.1, y
  entonces z/OS no puede conectar nunca) y el cortafuegos de su maquina
  dejar entrar ese puerto **solo desde z/OS**.  Por ejemplo, con el puerto
  3490 y z/OS en `DIRECCION` (una IPv4 o una red; con varias, un
  `--add-source` o una regla por cada una; las ordenes, como root o como
  administrador; `NEXT_STEPS.txt` las trae rellenas):

  ```
  firewall-cmd --permanent --new-zone=etape
  firewall-cmd --permanent --zone=etape --add-source=DIRECCION
  firewall-cmd --permanent --zone=etape --add-port=3490/tcp
  firewall-cmd --reload
  ```

  Con ufw: `ufw allow proto tcp from DIRECCION to any port 3490`.  En
  Windows, en una consola (cmd) como administrador (el instalador la pone
  al instalar el servicio):

  ```
  netsh advfirewall firewall add rule name=ETAPE-tape-server-ETP2 ^
    dir=in action=allow protocol=TCP localport=3490 ^
    remoteip=DIRECCION
  ```
- **El reloj**, con librerias de RMM.  La hora UTC del servidor y la de
  z/OS tienen que ser la misma, con dos minutos de margen: con ella decide
  el servidor si un volumen que `SCRDELTA` o `SCRFULL` dan por devuelto se
  ha vuelto a grabar.  La zona horaria de cada uno no importa.
  Comprobarlo antes del primer ACTIVATE: `D T` en z/OS (`IEE136I LOCAL:
  ... UTC: TIME=...`) y `date -u` en el servidor (en Windows,
  `(Get-Date).ToUniversalTime()` en PowerShell) dicen la misma hora UTC.
  El detalle, y un z/OS con el reloj TOD en hora local:
  `ETAPE_ADMIN_GUIDE.md`, 6.3.
- La web va ya construida (`web/dist`): no hace falta Node.js.

### 2.3 Maquina real (sin soporte en la beta, por su cuenta y riesgo)

ETAPE solo se ha probado en IBM Z Development and Test Environment.  Con
`EMULATOR=NO` en ETAPECFG el ACTIVATE no exige el tipo de maquina 1090 y
ETAPE se puede activar en un IBM Z real, por ejemplo uno de pruebas.  En
esa maquina dice en cada ACTIVATE `ETAP742W MACHINE TYPE tttt -
EMULATOR=NO: NOT SUPPORTED IN THE BETA, AT YOUR OWN RISK`, y `STATUS` lo
repite.  Nada de esta seccion tiene soporte en la beta: es lo que se sabe
y lo que no.

- **Las unidades tienen que existir en la configuracion de E/S**, en HCD
  y en el IOCDS del procesador: cada una, un UCB de cinta (3480, 3490 o
  3590) con su propia unidad de control, OFFLINE en el IPL, y **un
  subcanal en un camino de canal** (seccion 2.1).  En una maquina real,
  la forma prevista, **sin probar en ninguna maquina**: una unidad de
  control `NOCHECK` en un CHPID que ya exista y sus unidades, con un
  ACTIVATE dinamico del hardware, sin POR.  Una unidad definida solo
  para el sistema operativo tiene UCB pero no subcanal: ETAPE no la pone
  en linea y lo avisa en el ACTIVATE (`ETAP517W UNIT dddd NOT CONNECTED
  TO A SUBCHANNEL`); las demas siguen.
- **ETAPE recibe la E/S de sus unidades** por el gancho de STARTIO
  (seccion 2.1) y la contesta el mismo, tambien la del VARY ONLINE con que
  las pone en linea (la autodescripcion de cada unidad, con un token NED
  propio de su unidad de control: z/OS ve cada unidad como su propio
  subsistema) y la del DEACTIVATE, que las deja OFFLINE.  En IBM Z
  Development and Test Environment una traza de GTF no ve ningun SSCH,
  HSCH ni CSCH de sus unidades: ni en los trabajos, ni en un ciclo, ni con
  el MIH, un CANCEL, `FAIL,UNIT=` o un DEACTIVATE rechazado; solo MSCH,
  que no selecciona la unidad.
- **No esta probado en una maquina real:** si una unidad definida en un
  camino sin ninguna unidad de control fisica detras pasa el VARY ONLINE y
  la validacion de caminos de z/OS (al ponerla en linea y en la
  recuperacion de caminos); que pasa con la E/S que no es de un trabajo
  (por ejemplo `D M=DEV`) a una unidad libre de ETAPE si la STC muere, que
  entonces sigue su camino normal hacia el canal; y el coste por E/S para
  los demas dispositivos (`ETAPE_BETA_LIMITS.md`, 1).  Si una unidad no
  entra en linea, el ACTIVATE sigue con las demas y la nombra (`ETAP511W
  UNIT dddd NOT ONLINE RC=xxxxxxxx RS=xxxxxxxx`).
- Volver a la puerta: quitar la linea `EMULATOR=NO` con la STC parada; el
  ACTIVATE siguiente vuelve a negarse fuera de un 1090 (`ETAP716E`).

## 3. El binario de z/OS

### 3.1 Descargar y verificar

De la release de GitHub de la version, en el PC:

- `etape-zos-0.1.10.xmit`: la biblioteca de carga de z/OS (seccion 1).
- `SHA256SUMS`: la suma SHA-256 de cada fichero de la release.

**Antes de subir nada a z/OS**, comprobar la suma.  En Linux (con
`--ignore-missing` si no se bajaron todos los ficheros de la release):

```
sha256sum -c SHA256SUMS
```

En Windows (PowerShell), y comparar el `Hash` con la linea del fichero en
`SHA256SUMS` (las mayusculas no cuentan):

```
Get-FileHash -Algorithm SHA256 etape-zos-0.1.10.xmit
```

Y su procedencia, con la CLI de GitHub (`OWNER/REPO` es el repositorio de
ETAPE en GitHub):

```
gh attestation verify etape-zos-0.1.10.xmit --repo OWNER/REPO
```

Cada fichero de la release lleva una atestacion de Sigstore que hace el
flujo de publicacion (workflow) del repositorio: demuestra que el fichero
lo publico ese flujo de ese repositorio y que no ha cambiado desde
entonces.  No demuestra como se hizo el build de z/OS: los modulos se
construyen en el z/OS del propietario del proyecto, no en GitHub.  Si una
comprobacion falla, no subir el fichero.

### 3.2 Recibir el XMIT en z/OS

1. Un data set secuencial para el fichero, RECFM=FB, LRECL=80,
   BLKSIZE=3120:

   ```
   //ETAPALOC JOB (ETAPE),'ETAPE XMIT',CLASS=A,MSGCLASS=X,NOTIFY=&SYSUID
   //ALLOC    EXEC PGM=IEFBR14
   //XMIT     DD DSN=hlq.ETAPE.XMIT,DISP=(NEW,CATLG,DELETE),
   //            UNIT=SYSALLDA,SPACE=(CYL,(10,10)),
   //            DCB=(DSORG=PS,RECFM=FB,LRECL=80,BLKSIZE=3120)
   ```

2. Subir el fichero a ese data set **en binario** (en modo texto queda
   inservible).  Por FTP:

   ```
   ftp <direccion de z/OS>
   binary
   quote site recfm=fb lrecl=80 blksize=3120
   put etape-zos-0.1.10.xmit 'hlq.ETAPE.XMIT'
   quit
   ```

   O con la subida de ficheros de z/OSMF o de Zowe en modo binario (por
   ejemplo `zowe zos-files upload file-to-data-set etape-zos-0.1.10.xmit
   "hlq.ETAPE.XMIT" --binary`).

3. Recibirlo en una biblioteca que todavia no existe: RECEIVE la crea con
   los atributos de la original (PDS, RECFM=U).  En TSO:

   ```
   RECEIVE INDATASET('hlq.ETAPE.XMIT')
   ```

   y, cuando RECEIVE pide los parametros de restauracion:

   ```
   DATASET('hlq.ETAPE.LOADLIB')
   ```

   En lote, lo mismo con IKJEFT01 (la segunda linea de `SYSTSIN` es la
   respuesta).  Esta forma esta probada en z/OS 3.1: deja los cuatro
   modulos, identicos a los de la release.

   ```
   //ETAPRECV JOB (ETAPE),'ETAPE RECEIVE',CLASS=A,MSGCLASS=X,
   //             NOTIFY=&SYSUID
   //RECEIVE  EXEC PGM=IKJEFT01
   //SYSTSPRT DD SYSOUT=*
   //SYSTSIN  DD *
     RECEIVE INDATASET('hlq.ETAPE.XMIT') NONAMES
     DATASET('hlq.ETAPE.LOADLIB')
   /*
   ```

4. Comprobar que la biblioteca tiene los cuatro modulos (seccion 1), por
   ejemplo con `LISTDS 'hlq.ETAPE.LOADLIB' MEMBERS`.  El data set del XMIT
   ya no hace falta.

Despues, la seccion 4: lo primero, autorizar APF la biblioteca.

## 4. Instalacion en z/OS

1. Autorizar APF la biblioteca recibida (3.2): `SETPROG
   APF,ADD,DSNAME=hlq.ETAPE.LOADLIB,SMS` (o `VOLUME=volser` si SMS no la
   gestiona), y la misma biblioteca en la lista APF de PROGxx para el
   siguiente IPL (`APF ADD DSNAME(hlq.ETAPE.LOADLIB) SMS`).
2. `ETAPESRV_PROC.jcl` en una PROCLIB como miembro `ETAPESRV` (cambiar los
   nombres de data set a los de la instalacion; solo usa `STEPLIB` y
   `ETAPECFG`).  Tiene dos opciones, las dos `NO` en su linea `PROC`:
   `DEBUG=YES`, los mensajes de detalle, y `AUTOACT=YES`, que ETAPE se active
   solo al arrancar.  Se cambian ahi o en un solo arranque
   (`S ETAPESRV,DEBUG=YES`).  Dejar `AUTOACT=NO` hasta que la primera
   activacion (seccion 6) haya ido bien (`ETAPE_ADMIN_GUIDE.md`, 2.1).  Su
   EXEC lleva `TIME=NOLIMIT` y no se quita:
   la STC abre sockets, z/OS la trata como un proceso UNIX y su limite de
   CPU es el `TIME=` del JCL o, sin el, el de la clase STC de JES2; con una
   clase limitada (`$D JOBCLASS(STC),TIME`) acaba SEC6 FD1D (SIGXCPU) en
   cuanto gasta ese tiempo (IBM, z/OS 3.1 MVS JCL Reference, cap. 7).
3. La configuracion en el miembro de la DD `ETAPECFG`
   (`ETAPE_ADMIN_GUIDE.md`, seccion 3).  La STC lo tiene asignado con
   `DISP=OLD`: cambiarlo solo con la STC parada.  Ese `DISP=OLD` es tambien
   lo que impide un segundo ETAPESRV en el mismo z/OS, que no esta
   soportado: no cambiarlo a `SHR` ni anadirle `FREE=CLOSE`.
4. Con librerias de RMM, los trabajos de scratch en una biblioteca de
   JCL: `EXPROC` (la vuelta a scratch de RMM), `SCRDELTA` (la red de
   seguridad de los avisos), `SCRFULL` (todos los volumenes scratch, tras
   dar de alta volumenes) y `SCRDALOC`.  Cambiar en ellos los nombres de
   data set a los de la instalacion; el `STEPLIB` del ultimo paso de
   `SCRDELTA` y `SCRFULL` es la biblioteca de ETAPE (`ETAPSCRD`, AC 1).
   Lanzar `SCRDALOC` una vez, antes que cualquiera de los otros tres: crea
   el extracto de RMM y el data set de los mensajes de RMM
   (`hlq.ETAPE.RMM.EXTRACT` y `hlq.ETAPE.RMM.MESSAGE`), que RMM quiere ya
   catalogados.  Se puede repetir: un data set que ya esta se queda como
   esta.  SCRDELTA y SCRFULL toman las librerias de RMM cuyo nombre empieza
   por `LIB`; con otros nombres, cambiar esa condicion en los dos.  No
   lanzarlos a la vez: usan el mismo extracto.
5. Las salidas, tras cada IPL (abajo, "Tras cada IPL").

### Tras cada IPL: salidas OCE y de RMM (una sola vez)

Con el miembro PROGxx que escribe el instalador (`PROGET`) en IEASYSxx
(`PROG=ET`, junto a los demas), el IPL pone por si solo la APF de la
biblioteca y el `IFG019VM` de ETAPE en las tres salidas OCE (y, con una
libreria de RMM, `ETAPUX20` en `EDG_EXIT200`).  Las salidas se han visto en un
IPL de z/OS 3.1 y en uno de z/OS 3.2, este con la biblioteca en SMS; en los dos
la biblioteca ya estaba autorizada, asi que tras el primer IPL se mira su
entrada: `D PROG,APF,DSNAME=hlq.ETAPE.LOADLIB`.
En ese IPL z/OS dice `CSV424I ERROR IN PARMLIB MEMBER=PROGET` con `EXIT NOT
DEFINED` por cada linea DELETE del miembro (cinco, o seis con una libreria
de RMM): es lo normal, aun no hay nada que quitar.  Comprobarlo
con `D PROG,EXIT,EXITNAME=OCE_VOLUMEMOUNT` (un solo `IFG019VM`; lo mismo
en OCE_FILESTART y OCE_FILEEND) y, si no, las ordenes de abajo.  Sin ese
miembro en IEASYSxx, las ordenes de abajo tras cada IPL.  `EDG_EXIT200`
solo hace falta con librerias de RMM.

```
SETPROG EXIT,DELETE,EXITNAME=OCE_VOLUMEMOUNT,MODNAME=IFG019VM
SETPROG EXIT,DELETE,EXITNAME=OCE_FILESTART,MODNAME=IFG019FS
SETPROG EXIT,DELETE,EXITNAME=OCE_FILEEND,MODNAME=IFG055FE
SETPROG EXIT,ADD,EXITNAME=OCE_VOLUMEMOUNT,MODNAME=IFG019VM,DSNAME=hlq.ETAPE.LOADLIB
SETPROG EXIT,ADD,EXITNAME=OCE_FILESTART,MODNAME=IFG019VM,DSNAME=hlq.ETAPE.LOADLIB
SETPROG EXIT,ADD,EXITNAME=OCE_FILEEND,MODNAME=IFG019VM,DSNAME=hlq.ETAPE.LOADLIB
D PROG,EXIT,EXITNAME=OCE_VOLUMEMOUNT
SETPROG EXIT,ADD,EXITNAME=EDG_EXIT200,MODNAME=ETAPUX20,DSNAME=hlq.ETAPE.LOADLIB
D PROG,EXIT,EXITNAME=EDG_EXIT200
```

- Las tres salidas OCE: quitar los modulos de IBM y poner el `IFG019VM` de
  ETAPE en las tres.  `D PROG,EXIT` de cada una debe mostrar un unico
  `IFG019VM` activo.  Sin FORCE.  Si se olvida, el ACTIVATE falla con
  `ETAP104E`, `ETAP105I` y `ETAP082E` (y `ETAP757E` nombra la salida).  Con
  ETAPE activo las mira cada 10 segundos: si una falta o esta inactiva,
  `ETAP755E` (que hacer, `ETAPE_ADMIN_GUIDE.md`, 9.8).
- `ETAPUX20` en `EDG_EXIT200` (con DFSMSrmm arriba): avisa a ETAPESRV de
  cada volumen que RMM devuelve a scratch.  `D PROG,EXIT` debe mostrarla
  sola en estado A.  Si se olvida no falla nada: RMM devuelve los
  volumenes a scratch sin avisar (`EDG2444I` en el MESSAGE del EXPROC) y
  `SCRDELTA` los manda despues.
- El buffer de envio de TCP/IP (2.1), si no esta en el perfil.
- Despues, con OAM y DFSMSrmm arriba si hay librerias de RMM, `S ETAPESRV` y
  `F ETAPESRV,ACTIVATE`.  Con `AUTOACT=YES` en el procedimiento basta el `S`,
  y si el servidor de cintas aun no contesta, ETAPE conecta solo cuando
  vuelve.  ETAPE no espera a OAM, a DFSMSrmm ni a las salidas: sin las
  salidas OCE su ACTIVATE se rechaza y no se repite solo
  (`ETAPE_ADMIN_GUIDE.md`, 2.1).
- Para que nadie tenga que teclear nada: `PROG=ET` en IEASYSxx y, en lo que
  arranca el sistema (su automatizacion, o una lista de ordenes que respete
  el orden), `S OAM`, `S DFRMM` y, despues de ellas, `S ETAPESRV,AUTOACT=YES`.
  A TCP/IP no hace falta esperarlo.  COMMNDxx no respeta el orden de las
  tareas que arranca.

### LLA

ETAPE no necesita LLA.  ETAPESRV carga sus modulos por `STEPLIB` y
`SETPROG EXIT,ADD,DSNAME=` los lee de la biblioteca nombrada, sin pasar
por LLA.  `F LLA,REFRESH` no hace nada por ETAPE, y el operador necesita
para ella la autorizacion de RACF de LLA (si no la tiene, `CSV244I`, a
veces tras `ICH408I`).  Solo si la instalacion pone la biblioteca de
ETAPE en el LNKLST o en un miembro `CSVLLAxx`, cuando cambian sus modulos
hay que refrescar esa biblioteca: `F LLA,UPDATE=xx` con un `CSVLLAxx` que
la nombre (o `F LLA,REFRESH`, que refresca todas).  El operador necesita
acceso UPDATE a un perfil de la clase FACILITY que cubra la biblioteca o,
si ese perfil existe y no le da acceso, a su perfil DATASET; para
`F LLA,UPDATE,LIBRARY=`, solo FACILITY (IBM z/OS 3.1, "LLA parmlib data
sets and LLA-managed data sets",
https://www.ibm.com/docs/en/zos/3.1.0?topic=pr-lla-parmlib-data-sets-lla-managed-data-sets).

## 5. Instalacion del servidor de cintas

1. Copiar a la maquina del servidor `python_server/`, `web/dist`,
   `tools/` (las herramientas del operador), `deploy/` (el servicio) y el
   fichero `VERSION` (de el lee el servidor su version) con la estructura del repositorio: el servidor sirve la web de `web/dist`,
   junto a `python_server/` (en otro sitio, `--ui-dir`).
2. Una carpeta por libreria para sus imagenes (el servidor no las crea; ninguna
   debajo de una carpeta que se llame `etape-state` o `quarantine`, que son
   nombres de ETAPE), y el fichero de
   configuracion (`ETAPE_ADMIN_GUIDE.md`, seccion 4.2): cada libreria con
   sus `devices` (las mismas unidades que su rango `UNITS=`), sus
   volumenes y su capacidad.  En Windows, una carpeta creada en la raiz de
   un disco la leen todos los usuarios de la maquina, y estas tienen las
   cintas, los usuarios y el token de la API: 5.3 las restringe.
3. Arrancar el servidor como un servicio, que no depende de una sesion
   de usuario y vuelve a arrancar si falla (5.1 en Linux, 5.3 en
   Windows, 5.2 en Docker).  A mano, para una prueba:
   `python python_server/per_drive_server.py CONFIGURACION.json --host DIRECCION --port 3490 --api-port 3495 --log-file etape-server.log --log-max-bytes 52428800 --log-backups 10`.
   `--host` es la direccion por la que llega z/OS (por defecto solo
   127.0.0.1) y `--port`, el `SERVERPORT` de ETAPECFG; la API y la web
   quedan en 127.0.0.1:3495.  El log va al fichero de `--log-file`, que
   el servidor rota; sin el, a la salida de error.  Los eventos JSON (la
   salida estandar) y los errores de arranque de una linea (la salida de
   error) se guardan tambien.  Las opciones, en `ETAPE_ADMIN_GUIDE.md`,
   4.1; proteger la red de ETP2, en 4.5.1.
4. Los volumenes: darlos de alta en el servidor (web o API) y despues en
   RMM (`RMM ADDVOLUME ... STATUS(SCRATCH) LOCATION(libreria)
   MEDIATYPE(...) MEDIANAME(...)`, que tambien los entra en el catalogo de
   OAM); y, despues del primer ACTIVATE (seccion 6), lanzar `SCRFULL`
   (seccion 4, punto 4) para que el servidor sepa cuales son scratch: hasta
   entonces los cuenta como UNKNOWN, y sin ETAPE activo el trabajo no manda
   nada (`ETAP465W`, RC 8).  Si ETAPE se para a mitad o el servidor no los
   contesta todos, `ETAP758W` y RC 8: lanzarlo otra vez.
   Stand-alone: solo en el servidor (`tools/etape_standalone.py add`).
   Las herramientas toman el fichero de configuracion de `--config` o de
   la variable `ETAPE_CONFIG` (`etape_users.py`) y el token de la API de
   `--token-file` (`etape_standalone.py`: `etape-state/.etape-api-token`
   de la primera libreria).
5. La web: ya construida en `web/dist`; el servidor la sirve en `/ui/`
   (`http://127.0.0.1:3495/ui/`).  Los usuarios: `ETAPE_ADMIN_GUIDE.md`,
   seccion 7; el acceso desde otras maquinas, 5.1 (abajo).

### 5.1 En Linux

Lo mismo que en el punto 5, con Python 3.11 o posterior; las imagenes en
un sistema de ficheros local (ext4, xfs) o en una carpeta de red
(`ETAPE_ADMIN_GUIDE.md`, 4.3.2).  El servidor, como servicio de
systemd con el ejemplo `deploy/systemd/etape-server.service`: un usuario
propio sin privilegios, `Restart=on-failure` (nunca tras el codigo 2, una
configuracion o un arranque rechazados, ni el 75, el lease de otro
servidor), `LimitNOFILE=` suficiente (seccion 2.2), el log rotado en
`/var/log/etape` y el resto del sistema de solo lectura para el
(`ProtectSystem=strict`; `ReadWritePaths=`, la carpeta de la configuracion
y la de cada libreria).  Con `RequiresMountsFor=`, las mismas carpetas, el
servicio arranca despues de que se monten sus discos y para antes de que se
desmonten.  Ajustar las rutas y las opciones del fichero y:

```
sudo useradd --system --home-dir /srv/etape --shell /usr/sbin/nologin etape
sudo chown -R etape:etape /srv/etape
sudo cp deploy/systemd/etape-server.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now etape-server
python3 tools/etape_health.py --ready
```

Una libreria en otro disco de la maquina va en las dos lineas,
`ReadWritePaths=` y `RequiresMountsFor=`, con un blanco entre carpetas.  Una en
una carpeta de red va aparte: tiene su linea en `/etc/fstab`, una unidad que repite
el montaje hasta que el NAS vuelve y su propio `ReadWritePaths=-carpeta`
(`ETAPE_ADMIN_GUIDE.md`, 4.3.2).  El servidor no la espera: sirve las demas
librerias, y esa cuando su carpeta vuelve.  La primera libreria, siempre en un disco
de la maquina.

Si falta una carpeta en `ReadWritePaths=`, el arranque lo dice (`CANNOT WRITE IN
carpeta: Read-only file system`) y acaba con codigo 2: el servicio no se reintenta
solo (con una de red que no es la primera, se sirven las demas).  Anadirla,
`systemctl daemon-reload` y arrancar otra vez.

`systemctl stop etape-server` es la parada ordenada (SIGTERM: el servidor
cierra sus sesiones y sus volumenes).  Los eventos JSON y los errores de
arranque, en el diario: `journalctl -u etape-server`; el log, en
`/var/log/etape/etape-server.log`.  Para reiniciarlo con trabajos de cinta sin que
falle ninguno, `sudo python3 tools/etape_drain.py --token-file CLAVE restart`, con
`CLAVE` el fichero que tiene una clave de API de un usuario con el rol
`admin-seguridad`, que la hace en la web, **Mis claves de API** (la que deja el
instalador, de `etape-tools`, solo vale para `status`; sin usuarios, `--config
/srv/etape/etape.json` en lugar de `--token-file CLAVE`; `ETAPE_ADMIN_GUIDE.md`,
2.4): el servidor acaba con el codigo 80 y la unidad lo arranca otra vez a los
2 segundos (`RestartForceExitStatus=80`, `RestartSec=2`).  Si se cambia
`RestartSec=`, tambien `ETAPE_SUPERVISOR=systemd:SEGUNDOS`.

**La web desde otro equipo.**  La API y la web escuchan solo en
127.0.0.1 de la maquina del servidor.

- Para empezar, sin cambiar nada: un tunel SSH desde el PC del
  administrador (tambien desde Windows, con su orden `ssh`), con el
  puerto de la API (`--api-port`, 3495):

  ```
  ssh -L 3495:127.0.0.1:3495 usuario@servidor
  ```

  y `http://127.0.0.1:3495/ui/` en el navegador de ese PC mientras la
  sesion siga abierta.  El instalador da esta orden rellena (en su resumen
  y en `NEXT_STEPS.txt`, G).
- La web en la red: la API en otra direccion solo arranca con TLS y con
  al menos un usuario (el instalador ya hizo el administrador).  Sin eso,
  el servidor lo dice en una linea (`ETAPE: MANAGEMENT API NOT STARTED`)
  y el servicio de cintas sigue (`ETAPE_ADMIN_GUIDE.md`, 4.1).  En el
  servicio de systemd:
  1. El certificado y su clave (PEM; los de la instalacion, o uno de
     prueba como el de 5.2), legibles solo por root y el grupo `etape`:

     ```
     sudo install -d -o root -g etape -m 0750 /etc/etape
     sudo install -o root -g etape -m 0640 api.pem api.key /etc/etape/
     ```

  2. En el `ExecStart` de la unidad (`/etc/systemd/system/etape-server.service`,
     o `sudo systemctl edit --full etape-server`), junto a `--api-port`:
     `--api-host 0.0.0.0 --api-tls-cert /etc/etape/api.pem --api-tls-key
     /etc/etape/api.key` (o la direccion de la red de administracion en
     vez de `0.0.0.0`).
  3. Un reinicio planificado (sin trabajos de cinta, `F ETAPESRV,DEACTIVATE`
     antes y `F ETAPESRV,ACTIVATE` despues, `ETAPE_ADMIN_GUIDE.md`, 2.3):

     ```
     sudo systemctl daemon-reload
     sudo systemctl restart etape-server
     ```

  4. En el cortafuegos, el puerto de la API solo desde los PC de los
     administradores: como en 2.2, con su direccion y el puerto 3495 (en
     firewalld, en otra zona, por ejemplo `etape-admin`: z/OS no necesita
     la API ni esos PC el puerto de ETP2).
  5. La web: `https://<servidor>:3495/ui/`.  Por HTTP sin TLS no contesta.
     Para renovar el certificado, copiar los nuevos sobre los mismos ficheros:
     el servidor los toma en medio minuto, sin reiniciar
     (`ETAPE_ADMIN_GUIDE.md`, 7.1).
  6. Las herramientas del operador, tambien por https: `etape_standalone.py`,
     `etape_cloud.py`, `etape_drain.py` y `etape_diag.py` con `--url
     https://<servidor>:3495` (el nombre de su certificado, firmado por quien la
     maquina reconozca o por la autoridad de `--cafile FICHERO`).  Ninguna usa un
     proxy.  En la maquina del servidor, todas, y `etape_health.py`, necesitan
     tambien la direccion de la API: `--url https://127.0.0.1:3495` (con otra
     direccion que `0.0.0.0` en `--api-host`, esa, y `--cafile`).
     `etape_standalone.py`, `etape_cloud.py` y `etape_drain.py` la toman solo de
     `--url`. `etape_health.py` y `etape_diag.py` la toman tambien de la variable
     `ETAPE_API_URL` o, solo en Linux y solo de un servidor del mismo usuario (el
     servicio corre como `etape`), de la linea de ordenes del servidor. Sin ella,
     todas preguntan a `http://127.0.0.1:3495`, que ya no contesta.
     `etape_health.py` no comprueba el certificado en el loopback; las otras cuatro
     necesitan alli tambien `--insecure-loopback` (o `--cafile`), que solo vale para
     esta maquina.  Desde entonces, donde esta guia dice `etape_health.py --ready`
     (secciones 6, 7 y 8): `python tools/etape_health.py --url
     https://127.0.0.1:3495 --ready`.

  En Windows, lo mismo con la tarea: 5.3.

### 5.2 En un contenedor (Docker)

La imagen lleva el servidor, la web ya construida, las nueve
herramientas del operador (`etape_standalone.py`, `etape_users.py`,
`etape_health.py`, `etape_diag.py`, `etape_storage.py`,
`etape_cloud.py`, `etape_drain.py`, `etape_journals.py` y `etape_backup.py`) y el
servidor MCP (`etape_mcp.py`); corre con un
usuario sin privilegios (uid 1000) y sus datos van en un volumen montado
en `/data`.

1. Construir la imagen desde la raiz del repositorio (la web ya va
   construida en `web/dist`):

   ```
   docker build -f docker/Dockerfile -t etape-server:0.1.10 .
   ```

2. El volumen con la configuracion (`ETAPE_CONFIG=/data/etape.json`) y una
   carpeta por libreria (`tape_directory` es relativo a `/data`).  El
   formato y un ejemplo de libreria: `ETAPE_ADMIN_GUIDE.md`, 4.2.  Con los
   ficheros preparados en la carpeta actual de la maquina:

   ```
   docker run --rm -v etape-data:/data --entrypoint mkdir etape-server:0.1.10 -p /data/LIB3490
   docker run --rm -i -v etape-data:/data --entrypoint sh etape-server:0.1.10 \
     -c 'umask 077; cat > /data/etape.json' < etape.json
   docker run --rm -i -v etape-data:/data --entrypoint sh etape-server:0.1.10 \
     -c 'umask 077; cat > /data/cloud.json' < cloud.json
   ```

   La primera hace la carpeta de una libreria; la ultima es solo para la nube
   (`"credentials_file": "cloud.json"`; `ETAPE_ADMIN_GUIDE.md`, 4.3.3).  Lo que
   se hace asi es del usuario del contenedor, y solo el puede leer los
   ficheros.  `docker cp` los dejaria de root, y el servidor no podria leer las
   credenciales.

3. Arrancar.  ETP2 en el puerto 3490 (el `SERVERPORT` de ETAPECFG); la API
   y la web solo en el loopback del contenedor:

   ```
   docker run -d --name etape-server --hostname "etape-$(hostname)" \
     --restart unless-stopped --stop-timeout 120 -e ETAPE_SUPERVISOR=docker:1 \
     -v etape-data:/data -p 3490:3490 etape-server:0.1.10
   ```

   Con `--restart unless-stopped`, Docker lo vuelve a arrancar si falla y cuando
   arrancan la maquina o Docker, salvo que alguien lo haya parado.  Sin ella se
   queda parado.  Con `--stop-timeout 120` tiene tiempo para la parada ordenada,
   que puede tardar 105 s: sin ella, Docker acaba el proceso a los 10 s de
   pedirle que pare.  `ETAPE_SUPERVISOR=docker:1` dice al servidor que Docker lo
   arranca otra vez, un segundo despues de acabar, que es lo que pide un reinicio
   que no hace fallar ningun trabajo (`ETAPE_ADMIN_GUIDE.md`, 2.4): darla solo con
   un `--restart`.  Con una configuracion que el servidor rechaza, el
   contenedor acaba en el momento, y Docker puede volver a arrancarlo una y otra
   vez: `docker logs etape-server` dice por que, y `docker stop etape-server` lo
   deja parado mientras se corrige.

   El `--hostname` es el nombre de esta instalacion, y no lo puede tener
   otra: las copias en la nube dicen que maquina las hizo.  Con
   `$(hostname)` lleva el de la maquina que aloja el contenedor.  Dejar
   siempre el mismo, tambien si el volumen pasa a otra maquina: sin el,
   cada contenedor nuevo es otra maquina.  Un contenedor que se arranca con
   una copia de este volumen (una prueba, por ejemplo) necesita otro
   `--hostname` y, antes de arrancarlo, otro `prefix` en `cloud`
   (`ETAPE_ADMIN_GUIDE.md`, 4.3.3).

   El contenedor esta en UTC, y asi vale: los avisos de scratch llevan la
   hora en UTC (2.2).  Con `-e TZ='CET-1CEST,M3.5.0,M10.5.0/3'` (la zona de
   Europa central, en la forma POSIX, que no necesita ficheros de zonas en
   la imagen), las horas del log salen en esa zona; no hace falta para nada
   mas.  Si el contenedor ya llevaba `TZ`, dejarlo: las horas sin `Z` de la
   0.1.1 se leen con ella (`ETAPE_ADMIN_GUIDE.md`, 4.3).

   **Una libreria en una carpeta de red.**  La carpeta se monta en la maquina, no
   en el contenedor, con la linea de `ETAPE_ADMIN_GUIDE.md`, 4.3.2, y
   `uid=1000,gid=1000` en SMB; en NFS tiene que ser del 1000 en el NAS.  El
   contenedor la recibe con una opcion mas, `-v /mnt/tapes:/data/tapes`, y la
   libreria lleva `"tape_directory": "tapes/LIB3490"` y `"storage": "network"`.

   - Lo que se monta en la maquina despues de arrancar el contenedor no se ve
     dentro.  El servidor sirve mientras las demas librerias, y de esa dice que no
     esta montada (`not_mounted`).  Con la carpeta ya montada, y cuando ningun
     trabajo escriba, `docker restart etape-server`.  Si la libreria es de RMM, lanzar
     despues `SCRDELTA` (`ETAPE_ADMIN_GUIDE.md`, 6.2).
   - Con `-v /mnt/tapes:/data/tapes:rslave`, en Docker de Linux (no en Docker
     Desktop), se ve tambien lo que se monta despues, segun su documentacion.
     Todavia no esta probado con ETAPE.
   - El montaje lo repite, en la maquina, la unidad aparte de esa seccion
     (`etape-mount`).  Docker no tiene que esperar al NAS: si la version anterior de
     esta guia puso lineas en `sudo systemctl edit docker`, quitarlas, porque con
     ellas esperan todos los contenedores.
   - La primera libreria, en el volumen `etape-data`.  Si es la de la red y falta, el
     servidor la espera 5 minutos y acaba; Docker lo arranca otra vez, y entonces ve
     lo que ya este montado.
   - La carpeta de la libreria y, dentro, la del servidor (`etape-state`, sin la que
     no la abre), si no estan hechas todavia:
     `docker run --rm -v etape-data:/data -v /mnt/tapes:/data/tapes --entrypoint mkdir
     etape-server:0.1.10 -p /data/tapes/LIB3490/etape-state`.
   - Para probar la carpeta, como en esa seccion, con el diario en el volumen:

     ```
     docker exec -it -w /data etape-server python /app/tools/etape_storage.py /data/tapes/LIB3490
     docker exec -it -w /data etape-server python /app/tools/etape_storage.py /data/tapes/LIB3490 --crash-write diario.txt
     docker exec -it -w /data etape-server python /app/tools/etape_storage.py /data/tapes/LIB3490 --crash-verify diario.txt
     ```

     Antes del primer arranque del servidor, lo mismo con
     `docker run --rm -it -v etape-data:/data -v /mnt/tapes:/data/tapes -w /data
     --entrypoint python etape-server:0.1.10` en vez de `docker exec -it -w /data
     etape-server python`.

   Las herramientas se usan desde dentro:
   `docker exec etape-server python /app/tools/etape_standalone.py ...` y
   `docker exec -it etape-server python /app/tools/etape_users.py list`
   (la imagen pone `ETAPE_CONFIG=/data/etape.json`).  La imagen tiene un
   HEALTHCHECK (`tools/etape_health.py`, seccion 5.4): `docker ps` dice
   `healthy` cuando el servidor contesta; listo para servir cintas,
   `docker exec etape-server python /app/tools/etape_health.py --ready`.

   Las de las cintas en red y en la nube (`ETAPE_ADMIN_GUIDE.md`, 4.3.2 y
   4.3.3), igual:
   `docker exec etape-server python /app/tools/etape_cloud.py probe`.  Lo
   que pide el servidor parado (`rebuild`), en un contenedor aparte con los
   mismos `-v` que el servidor, tambien el de la carpeta de red:

   ```
   docker run --rm -v etape-data:/data -v /mnt/tapes:/data/tapes --entrypoint python \
     etape-server:0.1.10 /app/tools/etape_cloud.py rebuild LIBRERIA --into /data/tapes/CARPETA
   ```

   Para una libreria que esta en el volumen, sin el segundo `-v` y con
   `--into /data/CARPETA`.

4. La web y la API desde otras maquinas: hacen falta usuarios y TLS; sin
   usuarios el servidor no abre la API fuera del loopback (lo dice en una
   linea y el servicio de cintas sigue).
   - El primer usuario, con el servidor parado:

     ```
     docker run --rm -it -v etape-data:/data --entrypoint python \
       etape-server:0.1.10 /app/tools/etape_users.py add admin --role admin-seguridad --own
     ```

     `--own` es que la contrasena la escribe quien la va a usar.  Sin el, hay
     que cambiarla en la primera entrada (`ETAPE_ADMIN_GUIDE.md`, 7.2.1).

   - Un certificado y su clave en una carpeta que el usuario del
     contenedor (uid 1000) pueda leer, por ejemplo `./certs/api.pem` y
     `./certs/api.key` (los de la instalacion; para una prueba,
     `openssl req -x509 -newkey rsa:2048 -nodes -keyout certs/api.key -out
     certs/api.pem -days 30 -subj "/CN=etape.ejemplo" -addext
     "subjectAltName=DNS:etape.ejemplo"`).
   - Arrancar con la API en todas las direcciones y TLS:

     ```
     docker run -d --name etape-server --hostname "etape-$(hostname)" \
       --restart unless-stopped --stop-timeout 120 -e ETAPE_SUPERVISOR=docker:1 \
       -v etape-data:/data -v "$PWD/certs:/certs:ro" -p 3490:3490 -p 3495:3495 \
       etape-server:0.1.10 /data/etape.json --host 0.0.0.0 --port 3490 \
       --api-host 0.0.0.0 --api-port 3495 \
       --api-tls-cert /certs/api.pem --api-tls-key /certs/api.key
     ```

   - La web: `https://<maquina>:3495/ui/`.  Por HTTP sin TLS no contesta;
     sin sesion, la API da 401.
   - Las herramientas, con usuarios, necesitan una clave de servicio, de un
     usuario propio (`ETAPE_ADMIN_GUIDE.md`, 7.4): `admin`, solo con
     `admin-seguridad`, no toca ninguna cinta.

     ```
     docker exec -it etape-server python /app/tools/etape_users.py add etape-tools \
       --role operador --role admin-librerias
     docker exec etape-server python /app/tools/etape_users.py key etape-tools \
       --file /data/etape-tools.token
     ```

   - `etape_cloud.py` y `etape_standalone.py` se usan entonces con la direccion de la
     API y sin comprobar el certificado, porque la conexion no sale del contenedor;
     estas opciones van antes de la orden:
     `docker exec etape-server python /app/tools/etape_cloud.py --url
     https://127.0.0.1:3495 --insecure-loopback --token-file /data/etape-tools.token status`.

5. Con z/OS detras de NAT (Docker Desktop, WSL), la lista `addresses` de
   un sistema ve la direccion de la NAT, no la de z/OS: proteger la red
   (`ETAPE_ADMIN_GUIDE.md`, 4.5.1).

### 5.3 En Windows: una tarea programada

Windows no convierte un programa de Python en un servicio de verdad (del
Administrador de control de servicios) sin otro programa, y ETAPE no
instala ninguno.  `deploy/windows/install-etape-service.ps1` registra en
cambio una **tarea programada** que arranca con el sistema, antes de que
nadie inicie sesion, con una cuenta propia.  No es un servicio de Windows
(no sale en `services.msc`): la tarea ejecuta
`deploy/windows/etape_service.py`, que hace lo que haria un gestor de
servicios: arranca el servidor, guarda su salida en un fichero de consola,
lo vuelve a arrancar si falla (nunca tras el codigo 2 ni el 75, y como
mucho 5 veces en 10 minutos) o si se le pide reiniciarlo sin hacer fallar un
trabajo (`tools/etape_drain.py restart`, `ETAPE_ADMIN_GUIDE.md`, 2.4), y lo para
de forma ordenada cuando se le pide.  Solo usa lo que trae Windows (el Programador de tareas, `icacls`,
las cuentas locales) y el Python del servidor.

Hace falta Python 3.11 o posterior instalado para todos los usuarios (por
ejemplo en `C:\Program Files\Python314`: uno instalado para un solo
usuario no lo puede ejecutar la cuenta de la tarea).  Desde PowerShell
como administrador, en la carpeta del servidor.  Si PowerShell no carga el
script (la ejecucion de scripts esta deshabilitada, o el fichero no esta firmado
digitalmente), antes, en esa misma ventana,
`Set-ExecutionPolicy -Scope Process Bypass -Force`: solo vale para esa ventana, y
hace falta otra vez en cada una nueva (tambien en 7.1).  Una directiva de grupo
puede impedirlo.

```
.\deploy\windows\install-etape-service.ps1 -Install -Configuration D:\ETAPE\data\etape.json `
    -Python 'C:\Program Files\Python314\python.exe'
```

- La cuenta: por defecto el usuario local `etape`; si no existe se crea
  con una contrasena aleatoria que solo sirve para registrar la tarea (ni
  se muestra ni se guarda).  Si esa cuenta ya existe y la hizo el script
  (lo dice su descripcion), recibe otra contrasena aleatoria, usada igual:
  `-Install` se puede repetir tras `-Uninstall`.  Cualquier otra cuenta que
  ya existe, o una de dominio, necesita su contrasena con
  `-Credential (Get-Credential NOMBRE)`: no se pregunta nada;
  `-Account 'NT AUTHORITY\LOCAL SERVICE'` no la necesita.  Con una libreria
  en un NAS no valen ni la cuenta por defecto ni `LOCAL SERVICE`, porque el
  servidor de ficheros no las conoce: dar con `-Credential` una cuenta que tenga
  permiso en el recurso compartido (`ETAPE_ADMIN_GUIDE.md`, 4.3.2).  El NAS tiene que
  contestar durante `-Install`; despues, si falta cuando arranca el servidor, este
  sirve las demas librerias y abre esa cuando vuelve.  La cuenta recibe
  Modificar sobre la carpeta de la configuracion y la de cada libreria, y
  Leer sobre la instalacion, y el derecho de iniciar sesion como proceso por
  lotes si no lo tiene: sin el, Windows no ejecuta nunca la tarea.  Una
  directiva de la maquina o del dominio puede negarselo, y entonces
  `-Install` lo dice y para.  Una directiva de dominio que fija quien tiene ese
  derecho lo vuelve a quitar en su siguiente actualizacion, y la tarea deja de
  arrancar: incluir la cuenta en esa directiva.
- Quien lee los datos: la carpeta de la configuracion y la de cada libreria
  tienen las cintas, los usuarios y el token de la API.  Una que puedan leer
  todos los usuarios de la maquina (como la creada en la raiz de un disco)
  queda solo para el sistema, los administradores, quien instala y la cuenta,
  sin herencia; una cuenta a la que se le dio por su nombre (la de las copias
  de seguridad, por ejemplo) la conserva.  Una carpeta con otros ficheros que
  los de ETAPE no se cambia: un aviso lo dice y da la orden (en un servidor de
  ficheros se hace alli).  A mano, para un servidor que no arranca este script
  (`etape` es la cuenta con la que corre; en PowerShell como administrador):

  ```
  icacls D:\ETAPE\data /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" "$(whoami):(OI)(CI)F" "etape:(OI)(CI)M" /remove:g "*S-1-1-0" "*S-1-5-11" "*S-1-5-32-545"
  ```

  El log del servidor dice en cada arranque si otros pueden leer el token:
  `can be read by other users of this machine`.
- Quien puede cambiar los programas: la tarea los ejecuta con los permisos de
  la cuenta.  Una carpeta de instalacion que puedan cambiar todos los usuarios
  de la maquina (como la creada en la raiz de un disco) les deja solo el
  derecho a leerla, y lo mismo la carpeta en la que esta (`C:\ETAPE`) y la que
  tiene dentro los datos: quien pudiera cambiarles el nombre pondria otra en su
  sitio.  Una con otros ficheros
  que los de ETAPE, o la de Python, no se cambia: un aviso lo dice y da la orden
  (en un servidor de ficheros se hace alli).  A mano:

  ```
  icacls C:\ETAPE\server /inheritance:d
  icacls C:\ETAPE\server /remove:g "*S-1-1-0" "*S-1-5-11" "*S-1-5-32-545"
  icacls C:\ETAPE\server /grant "*S-1-5-11:(OI)(CI)RX" "*S-1-5-32-545:(OI)(CI)RX"
  icacls C:\ETAPE /inheritance:d
  icacls C:\ETAPE /remove:g "*S-1-1-0" "*S-1-5-11" "*S-1-5-32-545"
  icacls C:\ETAPE /grant "*S-1-5-11:(OI)(CI)RX" "*S-1-5-32-545:(OI)(CI)RX"
  ```

  Las tres ultimas, tambien para la carpeta que tiene dentro los datos, si es
  otra (`D:\ETAPE`), y despues de la orden de los datos: con ella ya no toman
  nada de la carpeta de encima.

- Los ficheros, en `C:\ProgramData\ETAPE\logs` (`-LogDirectory`):
  `etape-server.log`, el log, rotado a 50 MB con 10 guardados
  (`-LogMaxBytes`, `-LogBackups`), y `etape-console.log`, los eventos JSON
  y los errores de arranque (se rota al arrancar si pasa de 10 MB).  La
  carpeta de los logs tiene tambien el fichero de parada, asi que solo el
  sistema, los administradores y la cuenta pueden escribir en ella: el
  script restringe sus permisos (sin herencia; `%ProgramData%` deja crear
  ficheros a todos los usuarios) y rechaza una carpeta de logs con otros
  ficheros que los de ETAPE.
- Las opciones del servidor: `-ServerArguments` (por defecto `--host
  0.0.0.0 --port 3490 --api-port 3495`).
- `-Stop`: la parada ordenada.  Deja el fichero `etape-server.stop`, el
  servidor recibe CTRL+BREAK y cierra sus sesiones y sus volumenes; espera
  hasta `-StopWaitSeconds` (150) y solo si no acaba termina la tarea de
  golpe (sus volumenes se recuperan en el siguiente arranque, como tras un
  corte de luz).  Parar la tarea desde el Programador de tareas o con
  `Stop-ScheduledTask` es esa parada de golpe: usar `-Stop`.  Lo mismo al
  apagar o reiniciar Windows, que acaba los procesos de la tarea sin
  avisar: antes, `-Stop` (al arrancar, el servidor recupera sus volumenes
  de todos modos).
- `-Start`; `-Status` (el estado, el ultimo resultado y el final del
  fichero de consola); `-Uninstall` (para y quita la tarea; la cuenta, los
  logs, la configuracion y las cintas se quedan: `Remove-LocalUser -Name
  etape` quita la cuenta, si no la usa otra instalacion).  `-WhatIf` ensena
  lo que haria sin hacerlo.

**La web desde otro equipo** (el tunel SSH y las condiciones, en 5.1).
Para abrir la API a la red con TLS se vuelve a registrar la tarea con las
opciones nuevas, en un reinicio planificado (sin trabajos de cinta,
`F ETAPESRV,DEACTIVATE` antes y `F ETAPESRV,ACTIVATE` despues).  Desde
PowerShell como administrador, en la carpeta del servidor:

1. Anotar las opciones con que se instalo (la cuenta, `-Configuration`,
   `-Python`, `-LogDirectory` y las del servidor):
   `Get-ScheduledTask -TaskName 'ETAPE tape server' | ForEach-Object { $_.Principal.UserId; $_.Actions | Format-List Execute, Arguments }`.
   La primera linea es la cuenta: `etape` no necesita opcion, `SERVICIO LOCAL`
   (Windows la da en su idioma) es `-Account 'NT AUTHORITY\LOCAL SERVICE'`, una
   que creo este script con otro nombre es `-Account NOMBRE`, y cualquier otra se
   vuelve a dar con `-Credential`, para lo que hace falta su contrasena.  Sin ella, `-Install` usa `etape`.  `Execute` es `-Python`; en
   `Arguments`, la carpeta de `--console-log` es `-LogDirectory`, el fichero
   tras `--` es `-Configuration`, y lo que le sigue hasta `--log-file`, las
   opciones del servidor.
2. El certificado y su clave en una carpeta que solo lean el sistema,
   los administradores y la cuenta de la tarea (`etape` por defecto), por
   ejemplo `C:\ETAPE\certs`:

   ```
   icacls C:\ETAPE\certs /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" "etape:(OI)(CI)R" /remove:g "*S-1-1-0" "*S-1-5-11" "*S-1-5-32-545"
   ```

3. `-Uninstall` (para el servidor de forma ordenada y quita la tarea) y
   `-Install` con las mismas opciones y, en `-ServerArguments`, las de
   antes mas las de la API:

   ```
   .\deploy\windows\install-etape-service.ps1 -Uninstall
   $arguments = '--host','0.0.0.0','--port','3490','--api-port','3495',
       '--api-host','0.0.0.0','--api-tls-cert','C:\ETAPE\certs\api.pem','--api-tls-key','C:\ETAPE\certs\api.key'
   .\deploy\windows\install-etape-service.ps1 -Install -Configuration D:\ETAPE\data\etape.json `
       -Python 'C:\Program Files\Python314\python.exe' -LogDirectory D:\ETAPE\data\logs `
       -ServerArguments $arguments
   ```

4. La regla del cortafuegos para el puerto de la API, solo desde los PC
   de los administradores (2.2, con el puerto 3495 y otro nombre de
   regla), y la web en `https://<servidor>:3495/ui/`.  Por HTTP sin TLS no
   contesta; las herramientas, como en 5.1, punto 6.

### 5.4 Salud, disponibilidad y paquete de diagnostico

- `GET /api/v1/health`, sin token: el proceso contesta (vivo).  `GET
  /api/v1/ready`, sin token: 200 solo si el servidor puede servir cintas ya
  (ETP2 escuchando, la primera libreria abierta y, con alta disponibilidad, el
  nodo con la epoca); si no, 503 y los motivos.  Otra libreria cuya carpeta de
  red falta no lo quita: `libraries_missing` dice cuantas son
  (`ETAPE_ADMIN_GUIDE.md`, 4.3.2).  Un nodo en espera esta vivo pero no listo:
  un balanceador o un orquestador manda el trafico por `/ready`.
- `python tools/etape_health.py` (o `--ready`) los pregunta y acaba con 0
  o 1.  Encuentra la API por `--url`, por `ETAPE_API_URL` o, en Linux, por
  la linea de ordenes de un servidor que corre en la maquina con el mismo
  usuario (o root): nunca toma un proceso de otro usuario, cualquiera puede
  arrancar un programa con ese nombre; por https a la propia maquina no
  comprueba el certificado (no manda nada secreto).
- Lo que vigila el servidor y a quien avisa (alertas), y sus numeros para
  Prometheus (metricas), con ejemplos en `deploy/monitoring/`:
  `ETAPE_ADMIN_GUIDE.md`, 8.2 y 8.3.  Mirar desde fuera `/ready` o las metricas:
  un servidor muerto no avisa.
- Para soporte, un solo zip: `python tools/etape_diag.py --config
  CONFIGURACION.json` (la version, el sistema, la configuracion sin
  secretos, lo que dice la API, el espacio libre, el final de los logs y
  de los diarios, los nombres de los ficheros de estado).  Nunca lleva
  imagenes de cinta, la base de usuarios, el token ni claves:
  `ETAPE_ADMIN_GUIDE.md`, 8.1.  Solo manda el token de la API por https
  con el certificado comprobado (`--cafile`) o al loopback; por https al
  loopback con un certificado autofirmado, `--insecure-loopback`.  El log
  que toma es el vivo: el `--log-file` de la linea de ordenes del servidor
  o de su unidad de systemd (`/var/log/etape` en la disposicion del
  instalador), si no el de la configuracion; `--log` anade otros.

## 6. Primera activacion y comprobacion

1. Servidor listo (`python tools/etape_health.py --ready`: `ETAPE
   READY: OK`) y escuchando en la direccion por la que llega z/OS, no solo
   en 127.0.0.1 (el primer paso de Puesta en marcha lo dice).  OAM y
   DFSMSrmm activos si hay librerias de SMS.
2. `S ETAPESRV` (`ETAP005I READY FOR COMMANDS`) y `F ETAPESRV,ACTIVATE`:
   `ETAP510I` (las unidades ONLINE), `ETAP014I TCP CONNECTED OK` y, el
   ultimo, `ETAP010I`.  ETAPE pone ONLINE sus unidades: no hacer VARY
   ONLINE a mano.  Casi todos los mensajes de ETAPE llevan solo la ruta 11:
   se ven en SYSLOG u OPERLOG (el LOG de SDSF) o en una consola con la ruta
   11 (`ETAPE_ADMIN_GUIDE.md`, 10).  Si falla, 6.1.
3. `D U,,,dddd,n`: las unidades `O-NRD`.  `DS QT,dddd,n`: su identidad.
4. Un trabajo que escriba y lea una cinta scratch en el esoterico de
   ETAPE (abajo), y el log del servidor con sus `ETP2 MNTS` (status 0) y
   `ETP2 MOUNT`.

**El primer trabajo.**  El instalador escribe `zos/ETAPTEST.jcl` para sus
librerias: por cada una, un paso que descataloga el data set de la prueba
anterior (`CLEANn`), otro que escribe tres registros en una cinta scratch
con `UNIT=` su esoterico (`WRITEn`) y otro que los lee (`READn`).  Sin
`STORCLAS`: una libreria stand-alone queda fuera de SMS, y a una de SMS la
lleva su ACS.  Cambiar los nombres de data set a unos que se puedan crear
y lanzarlo: todos los pasos, RC 0.  A mano, para una libreria con el
esoterico `ETAPESA`:

```
//ETAPTEST JOB (ETAPE),'ETAPE TEST',CLASS=A,MSGCLASS=X,
//             NOTIFY=&SYSUID
//* Escribe y lee una cinta scratch con UNIT= el esoterico de ETAPE.
//CLEAN1   EXEC PGM=IDCAMS
//SYSPRINT DD SYSOUT=*
//SYSIN    DD *
  DELETE hlq.ETAPE.TEST1 NOSCRATCH
  SET MAXCC = 0
/*
//WRITE1   EXEC PGM=IEBGENER
//SYSPRINT DD SYSOUT=*
//SYSIN    DD DUMMY
//SYSUT1   DD *
ETAPE TEST RECORD 1
ETAPE TEST RECORD 2
ETAPE TEST RECORD 3
/*
//SYSUT2   DD DSN=hlq.ETAPE.TEST1,DISP=(NEW,CATLG,DELETE),
//            UNIT=ETAPESA,LABEL=(1,SL),
//            DCB=(RECFM=FB,LRECL=80,BLKSIZE=8000)
//READ1    EXEC PGM=IEBGENER,COND=(0,NE)
//SYSPRINT DD SYSOUT=*
//SYSIN    DD DUMMY
//SYSUT1   DD DSN=hlq.ETAPE.TEST1,DISP=OLD,UNIT=ETAPESA
//SYSUT2   DD SYSOUT=*
```

Con `UNIT=3490` (o sin `UNIT=` al leer), z/OS puede elegir una unidad
que no es de ETAPE y el montaje se queda esperando a un operador
(`IEF233A`): los trabajos nombran siempre el esoterico
(`ETAPE_ADMIN_GUIDE.md`, 6.4).  En una libreria stand-alone la cinta queda
con datos (PRIVATE): cuando ya no haga falta, descatalogar el data set
(`DELETE hlq.ETAPE.TEST1 NOSCRATCH` de IDCAMS, o el paso `CLEAN1` de la
siguiente vez) y devolverla a scratch en la web, en la pagina de su
libreria.

La pagina **Puesta en marcha** de la web comprueba estos pasos sola y
ensena el ETAPECFG que escribio el instalador (sin el, los rangos
`UNITS=` de cada libreria; `ETAPE_WEB_GUIDE.md`, 3).

### 6.1 Si z/OS no conecta o el ACTIVATE falla

| Mensaje | Que quiere decir | Que hacer |
|---|---|---|
| `ETAP013E SERVER NOT CONNECTED - ACTIVATE TO RETRY` | z/OS no tiene conexion TCP con el servidor. | Que el servidor este arrancado (`etape_health.py --ready`) y escuchando en la direccion y el puerto de `SERVERIP` y `SERVERPORT` de ETAPECFG (`--host`, `--port`; el primer paso de Puesta en marcha los dice), y que el cortafuegos de su maquina deje entrar ese puerto desde z/OS (2.2).  Despues, otro `F ETAPESRV,ACTIVATE`; no hace falta DEACTIVATE.  Con `AUTOACT=YES` el mensaje es `ETAP765W`, las comprobaciones son las mismas y ETAPE conecta solo. |
| `ETAP592E UNIT dddd HELO REFUSED ST=n texto` | El servidor rechazo la sesion; el texto dice por que. | `SYSTEM IDENTITY REQUIRED`, `INVALID SYSTEM IDENTITY` o `UNKNOWN SYSTEM n`: el nombre del sistema no es el del servidor: corregir `SYSTEM=` de ETAPECFG o `systems` de `etape.json`.  `ADDRESS NOT OF SYSTEM n`: z/OS conecta desde una direccion que no esta en `addresses` de ese sistema en `etape.json`: anadirla, con el servidor parado (`ETAPE_ADMIN_GUIDE.md`, 4.2.1).  El log del servidor dice ademas la direccion de la que llego.  `CAPABILITY WORD REQUIRED`: la STC es de un nivel anterior al del servidor: poner los dos al mismo nivel (7). |
| `ETAP716E MACHINE TYPE tttt NOT ALLOWED FOR THIS BUILD - ACTIVATE REJECTED` | La beta solo se activa en el tipo de maquina 1090: IBM Z Development and Test Environment o un entorno equivalente. | Usarla alli.  `EMULATOR=NO` no tiene soporte y es por cuenta y riesgo de la instalacion (2.3). |
| `ETAP104E OCE INSTALLATION CHECK FAILED` (con `ETAP105I` y `ETAP082E`) | El `IFG019VM` de ETAPE no es el unico modulo de OCE_VOLUMEMOUNT, OCE_FILESTART y OCE_FILEEND, o esta inactivo; `ETAP757E` dice en cual y que le pasa. | Con la STC parada (`P ETAPESRV`), `SET PROG=xx` o las ordenes `SETPROG` de la seccion 4; `D PROG,EXIT` de cada una debe ensenar un solo `IFG019VM`.  Despues, `S ETAPESRV` y `F ETAPESRV,ACTIVATE`.  Las ordenes de la seccion 4 son las de despues de un IPL: si `IFG019VM` ya esta en OCE_FILESTART u OCE_FILEEND, antes los tres `SETPROG EXIT,DELETE` de 7.2.  **Si `ETAP757E` dice `INACTIVE`**, basta `SETPROG EXIT,MODIFY,EXITNAME=` la salida `,MODNAME=IFG019VM,STATE=ACTIVE` y repetir el ACTIVATE en la misma STC: no quita nada y vale tambien si la STC anterior acabo mal.  Si la STC anterior acabo mal (CANCEL, ABEND) desde el ultimo IPL y ninguna otra se ha activado despues, solo anadir las salidas que falten (`SETPROG EXIT,ADD`), sin quitar ningun `IFG019VM`; con `ETAP504E`, `ETAP507E` o `ETAP571E`, seccion 7, "Guardar la biblioteca anterior".  Si `ETAP105I` dice `S=10`, no recargar nada: la misma seccion.  Con `S=11` las salidas estan bien y faltan 13 KB de ECSA fija para la copia del modulo: liberar ECSA y repetir el ACTIVATE; nada ha cambiado. |
| `ETAP517W UNIT dddd NOT CONNECTED TO A SUBCHANNEL` | La unidad esta en el IODF pero no tiene subcanal; las demas siguen. | En IBM Z Development and Test Environment, su linea en el mapa de dispositivos (`DEVMAP_EXAMPLE.txt`); despues, reiniciar el entorno con ese mapa y hacer el IPL (2.1). |

## 7. Actualizar a una version nueva

La parte de z/OS y el servidor de cintas van siempre a la misma version:
se actualizan juntos y, si hace falta, vuelven atras juntos.  Nunca una
version de z/OS con el servidor de otra (la web es la del servidor).
Cada version de z/OS llega en su propio XMIT y se recibe en una biblioteca
nueva; la anterior se queda para volver atras, y lo mismo la carpeta de la
instalacion anterior del servidor.

### 7.1 Los dos lados, en orden

Antes, con ETAPE en servicio: leer las notas de la version (dicen si
cambian `IFG019VM`, `ETAPUX20`, el servicio o los datos, y cualquier otro
paso) y preparar la biblioteca nueva de z/OS (7.2, puntos 1 y 2).
Despues:

1. Sin trabajos de cinta en las unidades de ETAPE, ni unidades aisladas: si
   `F ETAPESRV,STATUS` dice `ETAP307W` o `ETAP599W`,
   `F ETAPESRV,RECOVER,UNIT=ALL` hasta que no quede ninguna
   (`ETAPE_ADMIN_GUIDE.md`, 9.4).  Una aislada no da servicio hasta su
   RECOVER y, si se vuelve a la 0.1.1 o a la 0.1.0 (7.3), su ACTIVATE puede
   rechazarse tras recargar las salidas (`S=10`: "Guardar la biblioteca
   anterior", ultimo punto).
2. `F ETAPESRV,DEACTIVATE`: esperar a `ETAP011I` o a su rechazo, sin cancelar
   ETAPESRV mientras corre (hasta la 0.1.2, eso puede pedir un IPL).
   Si se rechaza, no seguir: `ETAPE_ADMIN_GUIDE.md`, 9.4, todavia con la
   version en servicio, y despues otra vez el DEACTIVATE.  Tras `ETAP011I`,
   `P ETAPESRV`.
3. Parar el servidor de cintas: `systemctl stop etape-server` (Linux),
   `.\deploy\windows\install-etape-service.ps1 -Uninstall` (Windows, en
   PowerShell como administrador y tras anotar las opciones con que se instalo:
   5.3, "La web desde otro equipo", punto 1; lo para de forma ordenada y quita
   la tarea) o
   `docker stop -t 120 etape-server` (Docker: 120 s para la parada
   ordenada; sin `-t`, un contenedor hecho sin el `--stop-timeout` de 5.2 se
   acaba a los 10 s).  Si no acaba y hay una carpeta de red,
   `ETAPE_ADMIN_GUIDE.md`, 4.3.2.
   Con `ha`, parar los dos nodos, primero el que espera: si solo se para el que da
   servicio, el otro lo toma enseguida, con la version anterior.  Sustituir la
   carpeta en los dos (punto 5) y, en el punto 6, arrancar primero uno y, cuando
   da servicio, el otro.
4. La copia de seguridad de la seccion 8: con el servidor ya parado, 8.4 (sin
   volver a arrancarlo).  `etape_backup.py` (8.3) no esta en la 0.1.6 ni en las
   anteriores: para usarlo, lanzarlo desde la carpeta de la version nueva, antes
   de sustituir nada.
5. Sustituir por los de la version nueva, en la misma carpeta (las rutas
   del servicio no cambian), el fichero `VERSION` de su raiz (de el lee el
   servidor su version: la de **Acerca de** del punto 8), `python_server/`,
   `web/dist`, `tools/`, `deploy/` y `docker/` con `.dockerignore`, tras
   guardar una copia de la carpeta de la instalacion anterior (por ejemplo
   `/opt/etape` como `/opt/etape-0.1.6`).  La carpeta de datos no se toca.
   En Linux, con una unidad instalada antes de la 0.1.9, copiar en
   `/etc/systemd/system/etape-server.service` las seis lineas de
   `ETAPE_ADMIN_GUIDE.md`, 2.4, y `systemctl daemon-reload`: sin ellas se sirven
   las cintas, pero el reinicio planificado se rechaza.
   En Docker, la imagen nueva se construye desde esa carpeta ya
   sustituida (su `VERSION` va dentro de la imagen) con su version
   (`docker build ... -t etape-server:0.1.10`), y un contenedor nuevo con el
   mismo volumen (`docker rm etape-server` y el mismo `docker run` con la
   imagen nueva y, si no los llevaba, el `--hostname`, el `--restart`, el
   `--stop-timeout` y el `-e ETAPE_SUPERVISOR=docker:1` de 5.2, que la orden de la
   0.1.6 no llevaba; si llevaba `-e TZ=`, tambien); la imagen anterior se
   queda.
6. Arrancar el servidor (`systemctl start etape-server`, el `docker run` o, en
   Windows, `-Install` con la cuenta y las opciones anotadas: mira otra vez quien puede
   leer los datos y cambiar los programas) y `python tools/etape_health.py
   --ready`: `ETAPE READY: OK` (en Docker, con `docker exec`, 5.2; con la API
   en TLS o en otro puerto, con su `--url`, 5.1, punto 6).
7. En z/OS, con la STC parada: 7.2, puntos 3 a 5.
8. `S ETAPESRV` y `F ETAPESRV,ACTIVATE`.  `ETAP010I` dice la version de la
   parte de z/OS, y la pagina **Acerca de** de la web la del servidor: las
   dos iguales.

### 7.2 La parte de z/OS

1. Descargar, verificar y recibir el XMIT de la version nueva (seccion 3)
   en una biblioteca nueva, por ejemplo `hlq.ETAPE.V0110.LOADLIB` para la
   0.1.10, y autorizarla APF (seccion 4, punto 1).
2. Leer las notas de la version: dicen si cambian `IFG019VM` o `ETAPUX20`
   y cualquier otro paso.
3. Con la STC parada (7.1, punto 2), poner la biblioteca nueva en todo lo
   que nombra la de ETAPE: el `STEPLIB` del procedimiento `ETAPESRV`, el
   del ultimo paso de `SCRDELTA` y `SCRFULL`, PROGxx (su lista APF y, en el
   `PROGET` del instalador, tambien el `DSNAME` de cada `EXIT ADD`) y el
   `DSNAME=` de los `SETPROG EXIT,ADD` de "Tras cada IPL" (y el refresco
   de LLA solo si la biblioteca esta bajo LLA: seccion 4, "LLA").  Un
   `EXIT ADD` que se quede con la biblioteca anterior carga su `IFG019VM` en
   el siguiente IPL, y ningun mensaje lo dice.
4. Las salidas que cambien (abajo), con la STC parada.
5. `SCRDELTA` y `SCRFULL`, si los instalados no llevan
   `RPTEXT TZ(UTC,+00:00)` en el paso EXTRACT: cambiar los dos por los de la
   version nueva y volver a poner los nombres y la condicion de la
   instalacion (seccion 4, punto 4).  Con los de antes el servidor sigue
   funcionando, pero deja PRIVATE mas volumenes devueltos.  Un trabajo
   propio: `ETAPE_ADMIN_GUIDE.md`, 6.3.

- Si cambia `IFG019VM` (lo dicen las notas de la version): con la STC
  parada, los tres `SETPROG EXIT,DELETE` de ETAPE y los tres `ADD` de la
  seccion 4 con la biblioteca nueva, antes del `S`.  La comprobacion: las
  seis ordenes responden `CSV420I`, y `D PROG,EXIT,EN=OCE_VOLUMEMOUNT,DIAG`
  (y lo mismo con `OCE_FILESTART` y `OCE_FILEEND`) muestra un solo
  `IFG019VM`.  El ACTIVATE dice ademas
  `ETAP107I OCE PROVIDER REPLACED - NEW COPY OF IFG019VM` si el modulo es
  otro.  No sale si es el mismo, ni, en la primera actualizacion desde la
  0.1.4 o una anterior, si z/OS lo carga donde estaba el de antes, y no es un
  error.  Si la recarga se olvida, ningun mensaje lo dice: esta
  version acepta la copia de una anterior, y entonces falta lo que arregla
  `IFG019VM`.  Esa comprobacion es la unica.  Entre versiones no compatibles, el ACTIVATE se rechaza con `ETAP507E`,
  `ETAP504E` o `ETAP571E`.  Sin IPL.  La STC tiene que haber parado tras un
  DEACTIVATE normal (`ETAP011I`); si acabo mal, el orden es otro (7.3,
  "Guardar la biblioteca anterior").
  Una version nueva puede dejar un bloque de paso nuevo en CSA hasta el
  IPL (`ETAP569I`; seccion 2.1), y un `IFG019VM` distinto, su copia (13 KB).

  ```
  SETPROG EXIT,DELETE,EXITNAME=OCE_VOLUMEMOUNT,MODNAME=IFG019VM
  SETPROG EXIT,DELETE,EXITNAME=OCE_FILESTART,MODNAME=IFG019VM
  SETPROG EXIT,DELETE,EXITNAME=OCE_FILEEND,MODNAME=IFG019VM
  ```

- Si cambia `ETAPUX20`:
  `SETPROG EXIT,DELETE,EXITNAME=EDG_EXIT200,MODNAME=ETAPUX20` y el ADD
  con el `DSNAME=` de la biblioteca nueva (lee el modulo de la
  biblioteca, sin LLA).
- Desde un build anterior a los pares name/token `ZETECT`, `ZETCHN` y
  `ZETLDGR1` (lo dicen las notas de la version): sin IPL, si ese build
  ya creaba `ZETAPEGN` (lo crean todos los de la beta); si no, un IPL
  antes.  Cambian `IFG019VM` y `ETAPUX20`: las dos recargas de arriba
  son obligatorias, a la ida y a la vuelta (7.3), y despues
  `D PROG,EXIT,EN=OCE_VOLUMEMOUNT,DIAG` (y lo mismo con
  `OCE_FILESTART` y `OCE_FILEEND`) muestra un solo `IFG019VM` en cada
  salida.  El primer
  ACTIVATE dice `ETAP567I` y `ETAP743I` y toma para el nucleo de canal
  unos 3,1 MB de ECSA fija, una vez por sistema hasta el IPL.  Los pares
  anteriores quedan hasta el IPL; no hay que hacer nada con ellos.
- Si la version trae un nucleo de canal nuevo (lo dicen las notas de la
  version), su primer ACTIVATE toma para el unos 3,1 MB de ECSA fija, una vez.
  El anterior queda hasta el IPL y se usa otra vez al volver atras.  Sin esa
  ECSA, el ACTIVATE se rechaza (`ETAP333E`).
- Un reinicio del servidor de cintas no pide recargar ninguna salida.

### 7.3 Volver atras los dos juntos

Volver a la version anterior es lo mismo que 7.1, con lo anterior y los
dos lados a la vez:

1. Sin trabajos de cinta ni unidades aisladas (7.1, punto 1).  Con librerias
   de RMM, mirar antes los volumenes retenidos (`ETAPE_ADMIN_GUIDE.md`, 6.5):
   cancelar las ordenes de sustitucion abiertas, dar los mandatos de RMM de
   cada respuesta y esperar a que el paso de cada volumen cuya orden se cancelo
   sea `hold` (`observed`, si tiene un `HOLD` de la instalacion).  Volver
   cada volumen `DIRTY` con un `HOLD` de la instalacion a su ultimo fichero
   confirmado, o apagar `rmm_agent` antes de arrancar el servidor anterior:
   uno anterior a la 0.1.3 quita ese `HOLD`, y RMM puede entonces liberar el
   volumen.
   Para volver a la 0.1.3 o a una anterior con `cloud` en la configuracion,
   llevar ahora todas las cintas al disco, con
   el servidor todavia en marcha (`ETAPE_ADMIN_GUIDE.md`, 4.3.3, "Quitar la
   nube").
   Despues, `F ETAPESRV,DEACTIVATE` y `P ETAPESRV`; parar el servidor.
2. Volver a poner la carpeta de la instalacion anterior (la copia de 7.1,
   punto 5; en Docker, un contenedor con la imagen anterior y el mismo
   volumen).  Solo si las notas de la version dicen que la nueva cambia
   los datos, tambien la copia de la carpeta de datos (seccion 8): lo que
   se escribio despues de esa copia no esta en ella.
   La 0.1.3 y las anteriores no arrancan con las claves `cloud` y `storage` en
   la configuracion: quitarlas antes (`cloud`, solo con todas las cintas en el
   disco: punto 1).
   Si una libreria esta en un NAS, tambien arrancan ahi, pero sin las
   protecciones de `ETAPE_ADMIN_GUIDE.md`, 4.3.2: un reinicio del servidor de
   ficheros podria perder datos que un trabajo dio por buenos.  Con el servidor
   parado, copiar antes la carpeta entera de esa libreria a un disco local y
   poner esa en su `tape_directory`.
   La 0.1.7 y las anteriores no arrancan mientras falta la carpeta de una libreria:
   si hay una en un NAS, volver a poner en el servicio las lineas que lo esperan
   (`ETAPE_ADMIN_GUIDE.md`, 4.3.2, `ExecStartPre=` y `TimeoutStartSec=`).
   La 0.1.8 y las anteriores no arrancan con estas claves en la configuracion:
   `security`, `journal_reads`, `tls` y `tls_names` de un sistema,
   `refuse_scratch_percent` de `disk_space` (tambien en una libreria) y, en
   `alerts`, `heartbeat_minutes` y los nombres de `mute` que son nuevos
   (`ETAPE_ADMIN_GUIDE.md`, 8.3); ni con las opciones `--etp2-tls-cert`,
   `--etp2-tls-key` y `--etp2-tls-client-ca` en la orden del servidor.  La 0.1.7 y
   las anteriores, tampoco con `metrics`, `alerts` ni `--instance-name`.  Quitarlas
   antes; TLS, tambien en z/OS (`ETAPE_ADMIN_GUIDE.md`, 4.5.2, "Volver atras").  Los
   usuarios valen como estan.
   Con librerias de RMM, si los `SCRDELTA` y `SCRFULL` de esa version no
   llevan `RPTEXT TZ(UTC,+00:00)`, su servidor lee la hora que mandan en su
   propia zona horaria: antes de arrancarlo, el servidor, o el contenedor
   (`-e TZ=`, 5.2), tiene que tener la zona horaria de z/OS, tambien con el
   horario de verano.
3. Arrancar el servidor y `python tools/etape_health.py --ready`.
4. En z/OS, la biblioteca anterior: el `STEPLIB` de `ETAPESRV` y el del ultimo paso
   de `SCRDELTA` y `SCRFULL` (7.2, punto 3), PROGxx (la lista APF y los `EXIT ADD`
   de `PROGET`) y, si sus salidas son distintas, los `SETPROG` con su `DSNAME=`
   (7.2).  Con el `ETAPSCRD` de la 0.1.7 o posterior y un `ETAPESRV` de antes de la
   0.1.7, esos trabajos acaban RC 8 con `ETAP758W` siempre que mandan algun aviso,
   aunque el servidor lo haya contestado. Tambien los `SCRDELTA` y `SCRFULL`
   anteriores, si la version nueva los cambio (7.2, punto 5): un servidor anterior
   rechaza la hora de los nuevos, y la STC para un minuto todos los avisos de
   scratch con cada rechazo.
5. `S ETAPESRV` y `F ETAPESRV,ACTIVATE`: las dos versiones, otra vez
   iguales.  Una version que no conoce `AUTOACT` dice `ETAP007W` con el
   procedimiento nuevo y arranca inactiva: el ACTIVATE, a mano.  Si se vuelve a
   poner su propio procedimiento, quitar `AUTOACT` de cada `S ETAPESRV` que da
   el sistema: con ese procedimiento el arranque acaba en un error de JCL
   (`IEFC657I`).

### Guardar la biblioteca anterior

No borrar la biblioteca de la version en servicio, ni la copia de la
instalacion anterior del servidor, hasta que la version nueva haya hecho
un `F ETAPESRV,DEACTIVATE` normal (`ETAP011I`).

- **Si la STC de la version en servicio acabo mal** (CANCEL, ABEND) y no
  se ha vuelto a arrancar, no se empieza por la version nueva.  Primero
  un ciclo con la version que murio y las salidas como estan, sin ningun
  `SETPROG`: `S ETAPESRV` y `F ETAPESRV,ACTIVATE` (la STC nueva reclama la
  que murio y libera sus unidades; si deja alguna aislada, 7.1, punto 1),
  despues `F ETAPESRV,DEACTIVATE` y `P ETAPESRV`.  Despues, la
  actualizacion de arriba con la version nueva.
- **Si esa version no llega a activarse**, `F ETAPESRV,DEACTIVATE` sin
  ACTIVATE, con ninguna unidad de ETAPE asignada a un trabajo.  Si responde
  `ETAP096I STARTIO HOOK REMOVED`, basta solo si ningun trabajo esperaba en
  una unidad de ETAPE cuando acabo mal y `F ETAPESRV,STATUS` no dice ninguna
  unidad aislada: se sigue con la actualizacion.  Si no, no recargar las
  salidas: corregir la causa, repetir el ACTIVATE con ellas como estan
  (`RECOVER,UNIT=` se rechaza en ese estado) y despues 7.1, punto 1.
  Si no (`ETAP622W` con `R=2`), el ACTIVATE se rechazo antes de reclamar la
  STC que murio, por ejemplo por un error en ETAPECFG: corregir lo que dice
  su mensaje y repetir el ACTIVATE (`ETAPE_ADMIN_GUIDE.md`, 9.4).
  La 0.1.1 y la 0.1.0 dicen ahi `ETAP250E` en vez de `ETAP622W`, y ETAPE
  queda fuera del camino de la E/S hasta el siguiente ACTIVATE bueno; su
  DEACTIVATE responde `ETAP084W`, y `P ETAPESRV`, `ETAP240W`.  Corregir la
  causa y repetir `F ETAPESRV,ACTIVATE` cuanto antes; si esta en ETAPECFG,
  `C ETAPESRV` (no cambia nada de la que murio), corregirla, `S ETAPESRV` y
  `F ETAPESRV,ACTIVATE`.  Si dice `ETAP105I` con `S=10`, el punto de `S=10`,
  abajo.
- **Por que.**  Cuando la STC muere, ETAPE deja su parte en el camino de
  la E/S para que ningun trabajo se quede esperando: la E/S de una unidad
  de ETAPE asignada acaba con su error de E/S.  Esa parte solo la puede
  reclamar o quitar una version compatible con la que murio.  Una version
  que la cambia la rechaza: su ACTIVATE responde `ETAP297E OWNER RECLAIM
  RETAINED` y `ETAP082E ACTIVATE FAILED`, o `ETAP713E ANOTHER STARTIO
  HOOK`, y su `F ETAPESRV,DEACTIVATE` sin ACTIVATE responde `ETAP084W NOT
  ACTIVE - IGNORED`.
- **Si ya se arranco la version nueva y se ve uno de esos mensajes:**
  `P ETAPESRV` (tras `ETAP297E` puede rechazarse, con `ETAP252E` y
  `ETAP240W`: entonces `C ETAPESRV`, que no cambia nada de la que murio),
  volver a la biblioteca anterior (su `STEPLIB`), hacer con ella el ciclo
  del primer punto, con las salidas como estan, y despues volver a la
  version nueva.  Solo si ese ACTIVATE dice que las salidas son de otra
  version (`ETAP504E`, `ETAP507E` o `ETAP571E`): `P ETAPESRV` (si responde
  `ETAP240W`, `C ETAPESRV`), los tres `SETPROG EXIT,DELETE` y los tres
  `ADD` de la seccion 4 con la biblioteca
  anterior, y otra vez `S` y `ACTIVATE` (si la que murio es la 0.1.1 o la
  0.1.0, el punto de `S=10`, abajo).  No hace falta un IPL; sin la
  biblioteca anterior, en cambio, seria la unica salida.
- **Cuando se recargan las tres salidas si la STC acabo mal.**  En este
  orden:
  1. `S ETAPESRV` y `F ETAPESRV,ACTIVATE` con las salidas como estan.
  2. Mas tarde, y solo si hay que cargar otra `IFG019VM`, el orden normal:
     sin trabajos de cinta ni unidades aisladas (7.1, punto 1),
     `F ETAPESRV,DEACTIVATE` (`ETAP011I`), `P ETAPESRV`, los tres
     `SETPROG EXIT,DELETE` y los tres `ADD` (la comprobacion, en 7.2),
     `S ETAPESRV` y `F ETAPESRV,ACTIVATE`.

  **Nunca un `SETPROG EXIT,DELETE` ni un `SET PROG=xx` de estas salidas con
  ETAPE activo**: quitan de la memoria la copia de `IFG019VM` que se esta
  usando, y lo que este dentro de ella falla.  La unica orden que se da con
  ETAPE activo es la que repara la salida que nombra `ETAP755E`
  (`ETAPE_ADMIN_GUIDE.md`, 9.8).  Con la STC muerta y sin sustituta activa, tampoco, salvo
  en estos casos: las salidas de otra version (`ETAP504E`, `ETAP507E` o
  `ETAP571E`, el punto de arriba), el `S=10` de la 0.1.1 y la 0.1.0 (el
  punto siguiente) y, desde la 0.1.2, las salidas que falten o esten
  inactivas (`ETAP104E` sin `S=10`), que se anaden o se activan
  (`STATE=ACTIVE`; seccion 6.1, `ETAP104E`) antes de repetir el ACTIVATE.
- **Si ya se recargaron antes de ese ACTIVATE.**  La 0.1.2 y las
  posteriores aceptan la copia nueva: el ACTIVATE sigue (`ETAP107I`; 7.2).
  La 0.1.1 y la 0.1.0 rechazan todo ACTIVATE con `ETAP104E` y `ETAP105I`
  con `S=10`; su biblioteca no lo arregla, ni recargar las salidas otra
  vez.  Se sale sin IPL con una version posterior, arrancada directamente
  y sin el ciclo del primer punto: 7.1 desde el punto 3, con sus salidas.
  Antes hay que acabar la STC del ACTIVATE rechazado: ahi `P ETAPESRV` se
  rechaza (`ETAP240W`), asi que `C ETAPESRV`, que no cambia nada de la que
  murio.
- **Si es esta version la que responde `S=10`**, un programa sigue dentro
  de ETAPE: repetir `F ETAPESRV,ACTIVATE` a los pocos segundos (si no cesa,
  `ETAPE_ADMIN_GUIDE.md`, 9.7).  Las unidades aisladas no lo causan: se
  recuperan despues de ese ACTIVATE.
- **Si es la 0.1.1 o la 0.1.0 tras un DEACTIVATE normal**,
  `F ETAPESRV,STATUS` en esa misma STC:
  - **Si hay unidades aisladas** (`ETAP307W U=dddd PH02 ISOLATED`, o
    `ETAP599W nnn UNITS IN PH02` con mas de 8), repetir el ACTIVATE no
    sirve: `F ETAPESRV,RECOVER,UNIT=ALL` (`ETAP596I` cuenta las recuperadas,
    `CLEARED`, y las rechazadas, `REFUSED`) y despues `F ETAPESRV,ACTIVATE`.
    Con ETAPE inactivo, el RECOVER pide cada unidad fuera de linea y libre,
    como la deja el DEACTIVATE.  Si rechaza alguna, `RECOVER,UNIT=dddd` dice
    por que: `ETAP447E`, no lo esta; `ETAP448E`, el caso siguiente.
  - **Si no**, un programa sigue dentro de ETAPE: el punto anterior.

## 8. Copia de seguridad y restauracion

Hay tres maneras de hacer la copia.  Las dos primeras no paran las cintas:

| Manera | Cuando conviene | Seccion |
|---|---|---|
| Una instantanea del disco | El disco la sabe hacer (LVM, las instantaneas de volumen de Windows, un NAS, una maquina virtual). | 8.2 |
| `etape_backup.py` | Siempre: no pide nada al disco, copia solo lo que cambio y comprueba cada cinta. | 8.3 |
| Copiar la carpeta con el servidor parado | Una vez, antes de un cambio grande. | 8.4 |

**Nunca copiar la carpeta con el servidor en marcha** con `cp`, `rsync`,
`robocopy` o un programa de copias que no haga una instantanea: lee cada
fichero en un momento distinto, y una cinta y su diario de dos momentos no
casan.  Al restaurarla, el servidor retendria las que se escribian entonces.

### 8.1 Que hay que copiar

**La carpeta de datos entera** (la del instalador: `/srv/etape`, en Windows
`%ProgramData%\ETAPE`):

- `etape.json` y `etape.json.prev` (la configuracion y la copia que la
  API guarda antes de cambiarla), `setup-answers.json` (las respuestas del
  instalador), `zos/` (los ficheros de z/OS) y `logs/` (opcional).
- Cada carpeta de libreria: las imagenes `*.aws`, `etape-state/` (los
  diarios de los volumenes, los indices, las huellas, el estado de scratch
  o el catalogo stand-alone y sus diarios) y `quarantine/` (opcional: lo
  que espera a borrarse).
- En la libreria principal (la primera de `etape.json`), ademas, dentro
  de su `etape-state/`: `admin/` (los usuarios, `etape-users.db` con sus
  `etape-users.db-wal` y `etape-users.db-shm` si estan, el diario de
  administracion `etape-admin-*.jsonl` y los servidores registrados
  `etape-peers.json`), `audit/` (la auditoria), `.etape-has-users` y `.etape-api-token` (la
  clave de las herramientas).

**Y lo que este fuera de esa carpeta:**

- La carpeta entera de cada libreria que tenga su `tape_directory` en otro
  sitio (un NAS, por ejemplo).
- Los ficheros que nombra la configuracion, si estan en otro sitio: el
  `token_file` de `metrics`; el `secrets_file` y el `ca_file` de cada destino
  de `alerts`; el `credentials_file` y el `ca_file` de `cloud`.
- El certificado y la clave de TLS de la API (5.1) y, con `tls` en un sistema, los
  tres ficheros de `--etp2-tls-cert`, `--etp2-tls-key` y `--etp2-tls-client-ca`
  (`ETAPE_ADMIN_GUIDE.md`, 4.5.2).
- La definicion del servicio: la unidad
  `/etc/systemd/system/etape-server.service` y, si los hay, su carpeta
  `etape-server.service.d`, `etape-mount.service` y la linea de `/etc/fstab`
  de una carpeta de red; o la cuenta y las opciones de la tarea de Windows
  (5.3):
  `Get-ScheduledTask -TaskName 'ETAPE tape server' | ForEach-Object { $_.Principal.UserId; $_.Actions | Format-List Execute, Arguments }`.

Con `cloud`, las cintas que solo estan en la nube no van en la copia: su
imagen esta en el bucket.  No borrar alli las copias que necesite una copia
de seguridad.

La copia lleva los usuarios, las claves y las contrasenas del servidor:
guardarla donde solo la lean quienes lo administran.

### 8.2 Una instantanea del disco

El servidor no contesta a z/OS que una cinta esta escrita hasta que lo esta en
el disco.  Por eso el disco, en cualquier instante, es el que quedaria tras un
corte de luz, y el servidor sabe arrancar de ahi: cada cinta tiene todo lo que
se confirmo, y las que un trabajo estaba escribiendo quedan retenidas en su
ultimo fichero confirmado (8.5, punto 8).

Lo que hay que cumplir:

- **La carpeta de cada libreria, entera en un solo volumen**, y ese volumen en
  una sola instantanea: las imagenes y `etape-state/` van juntas.
- Dos librerias en dos discos pueden tener cada una su instantanea, de dos
  momentos: ninguna necesita a la otra.  Los usuarios y la auditoria son los de
  la principal.
- Lo que esta fuera de la carpeta (8.1) se copia aparte.
- Una instantanea en el mismo disco no es una copia: se pierde con el.  Hay que
  llevarla a otro sitio, y `etape_backup.py` lo hace leyendo de ella.

**Linux con LVM**, con las cintas en `/srv/etape` (el volumen `vg0/etape`, con
sitio libre en `vg0` para lo que se escriba mientras exista la instantanea):

```
lvcreate --snapshot --size 20G --name etape-snap vg0/etape
mount -o ro /dev/vg0/etape-snap /mnt/snap          # XFS: -o ro,nouuid
python3 tools/etape_backup.py copy --config /mnt/snap/etape.json --to /mnt/nas/etape
umount /mnt/snap
lvremove -y vg0/etape-snap
```

**Windows**: un programa de copias que use las instantaneas de volumen (VSS), o,
en Windows Server, `diskshadow` como administrador, con las cintas en `D:`:

```
set context persistent
add volume D: alias etape
create
expose %etape% S:
```

La instantanea queda en `S:` y se copia con `etape_backup.py`
(`--config S:\ETAPE\etape.json`); despues, en `diskshadow`,
`delete shadows exposed S:`.

En los dos casos, con la configuracion de la instantanea, el programa lee de ella
las librerias cuyo `tape_directory` es relativo.  De una con la ruta entera hay
que decirle donde esta en la instantanea: `--library LIB3490=/mnt/snap/lib3490`.
Si no, la lee del disco en uso, que tambien vale (8.3).

**Un NAS**: su propia instantanea de la carpeta compartida.  **Una maquina
virtual**: la de la maquina con todos sus discos.

### 8.3 `etape_backup.py`: la copia sin parar y sin instantanea

```
python tools/etape_backup.py copy --config /srv/etape/etape.json --to /mnt/nas/etape
python tools/etape_backup.py copy --config /srv/etape/etape.json --to /mnt/nas/etape --keep 30
python tools/etape_backup.py list /mnt/nas/etape
python tools/etape_backup.py verify /mnt/nas/etape
```

- `--to` es una carpeta suya, vacia la primera vez, **en otro disco o en un
  NAS**.  Se lanza con la cuenta del servidor (en Linux,
  `sudo -u etape python3 ...`) o con otra que pueda leer sus carpetas.
- Lee cada cinta y la compara con la suma SHA-256 de su diario.  Una que un
  trabajo tiene se deja para el final y, si sigue en uso, se copia como estaba en
  su ultimo fichero confirmado, aunque el trabajo le siga anadiendo ficheros.  Una
  que se vuelve a escribir desde el principio mientras se lee se mira otra vez,
  hasta cinco; si no para, cuenta como una que no se puede copiar (abajo).  No
  toma el cerrojo del servidor ni escribe nada en sus carpetas.
- La primera copia es entera.  Las siguientes leen y escriben solo las cintas
  que cambiaron, cada una entera.  Todas se pueden restaurar solas.
- Lleva tambien el estado de las librerias, los usuarios, la configuracion y los
  ficheros que ella nombra.  Cualquier otro (el certificado y la clave de la API,
  los tres de `--etp2-tls-*`, `setup-answers.json`), con un `--also FICHERO` por
  cada uno.  No lleva la cuarentena, `logs/`, `zos/` ni la definicion del servicio.
- Lee como mucho 100 MB por segundo, para dejar disco a los trabajos.
  `--mb-per-second` lo cambia; 0 es sin limite.
- Nunca borra nada, salvo con `--keep N`: despues de una copia sin fallos, deja
  las N ultimas y quita las cintas que solo tenian las anteriores.  Mientras un
  `verify` o un `restore` lee de esa carpeta no quita nada, y lo dice.
- Si una cinta no se puede copiar (su imagen o su diario estan danados, su carpeta
  no contesta), la copia conserva la que tenia la anterior, lo dice (`NOT RIGHT`)
  y acaba con el codigo 1.  Codigos: 0, todo bien; 1, algo no esta bien; 2, la
  orden no es correcta.
- Una cinta que no cambio no se vuelve a leer, ni en el servidor ni en la carpeta de
  las copias.  Un disco del servidor que se estropea lo descubre el repaso periodico
  de las imagenes, que hay que encender (`image_scrub`: `ETAPE_ADMIN_GUIDE.md`,
  6.5); uno de las copias, `verify`.

Lanzarla cada dia (cron, un temporizador de systemd o el Programador de tareas)
y avisar si no acaba con 0.  `verify` lee la copia entera y la compara: una vez
al mes.

**Si `verify` dice que una cinta de la copia esta danada (`DAMAGED`)**, todas las
copias que tienen esa misma imagen lo estan, y las de cada dia no la arreglan:
cuentan la cinta como una que no cambio.  Lanzar una vez

```
python tools/etape_backup.py copy --config /srv/etape/etape.json --to /mnt/nas/etape --check
```

que lee tambien lo que ya estaba copiado y vuelve a escribir, desde su cinta, la
imagen danada: con eso quedan bien todas las copias que la tienen.  Si la cinta ha
cambiado desde entonces, la copia nueva ya lleva otra imagen y la danada no se puede
arreglar.  Y mirar el disco de las copias, que ha perdido datos.

En un contenedor, con otra carpeta montada (`-v /mnt/nas/etape:/backup` al crear
el contenedor, con permiso para el uid 1000):

```
docker exec etape-server python /app/tools/etape_backup.py copy --to /backup
```

Y para restaurarla en un volumen nuevo, antes de crear el servidor:

```
docker run --rm -v etape-new:/data -v /mnt/nas/etape:/backup --entrypoint python \
  etape-server:0.1.10 /app/tools/etape_backup.py restore /backup /data
```

### 8.4 Con el servidor parado

Mientras tanto no sirve cintas.  Sin trabajos de cinta,
`F ETAPESRV,DEACTIVATE`, parar el servidor (7.1, punto 3; en Windows, aqui con
`-Stop`, que conserva la tarea, y no `-Uninstall`), copiar todo lo de 8.1,
arrancarlo (en Windows, `-Start`) y `F ETAPESRV,ACTIVATE` en la misma STC (sin
`P` ni `S`).

### 8.5 Restaurar, paso a paso

1. **Que el servidor viejo no este en marcha**, ni pueda arrancar solo.  Con
   `ha`, parados los dos nodos.
2. **Traer la copia.**
   - De `etape_backup.py`, a una carpeta vacia o nueva.  En Linux, la carpeta se
     hace y se da **antes** a la cuenta del servicio (en una maquina nueva, crear la
     cuenta como en 5.1), y tambien la de cada libreria que este fuera de ella.
     Lanzada por root, la restauracion da todo lo que trae al dueno de la carpeta
     (si root no tiene permisos en el NAS, con `sudo -u etape`):

     ```
     sudo install -d -o etape -g etape -m 0750 /srv/etape
     sudo python3 tools/etape_backup.py restore /mnt/nas/etape /srv/etape
     ```

     No cambiar el dueno despues, ni siquiera al mismo, como hacen la receta de 5.1
     y el instalador: cambia una hora de cada fichero que el servidor mira, y el
     primer arranque leeria todas las cintas.  En Windows basta la segunda orden,
     con `python` y sus rutas.

     Trae la ultima copia, o la de `--copy FECHA` (`list` las ensena).  Nunca
     escribe encima de nada.  Compara cada fichero al escribirlo y deja la
     configuracion para el final.  Una libreria con la ruta entera en
     `tape_directory` va a esa ruta, o a la que se diga con
     `--library LIB3490=/otra/carpeta`.  Los ficheros que estaban fuera de la
     carpeta quedan en `other-files/`, y dice donde iba cada uno.  Una cinta que
     este danada en la copia no se trae, y dice que otra copia tiene otra imagen
     de ella.
   - De una instantanea, o de una copia con el servidor parado: la carpeta de
     datos, y la de cada libreria que este fuera de ella, en las mismas rutas
     (o en otra con la misma estructura: `tape_directory` es relativo a
     `etape.json`).  Despues, en Linux, `chown -R etape:etape /srv/etape` (el
     usuario del servicio).
3. **Los permisos, en Windows**: `-Uninstall` y otra vez `-Install` con las
   mismas opciones (5.3: da a la cuenta Modificar sobre las carpetas y se las
   quita a los demas usuarios de la maquina), o el `icacls` de 5.3: una
   carpeta que se vuelve a crear tiene los permisos de su disco.
4. **Lo que estaba fuera**: los certificados, los ficheros de claves y el servicio,
   como estaban.  Si el servidor se arranca a mano o en un contenedor, sin
   `--log-file`, tambien la carpeta del log que dice la configuracion (la del
   instalador: `logs`, en la carpeta de datos), vacia y de la cuenta del servicio:
   la copia no la trae, y sin ella el servidor no arranca (`CANNOT OPEN THE LOG
   FILE`).
5. **Comprobar** todas las cintas antes de arrancar:
   `python tools/etape_backup.py verify /srv/etape/etape.json`.  Dice cuales
   estan bien, danadas o perdidas, y no cambia nada.  Lee todas las cintas: hace
   falta con una instantanea o una copia de la carpeta; `restore` ya comparo
   cada una al escribirla.
6. **Con `cloud`**, una cinta escrita despues de la copia puede estar en el bucket,
   mas nueva que la de la copia.  Se trae ahora, antes de arrancar: apartar su
   imagen y su diario y `etape_cloud.py ... rebuild LIBRERIA VOLSER --into CARPETA`
   (`ETAPE_ADMIN_GUIDE.md`, 4.3.3).  La lista de 8.6, punto 2, dice cuales son.
7. **Arrancar** el servidor, esperar a
   `python tools/etape_health.py --ready` (con la API en TLS, con su `--url`:
   5.1, punto 6) y `F ETAPESRV,ACTIVATE`.  Si la carpeta se restauro sin
   `etape_backup.py`, el primer arranque lee todas las cintas para
   comprobarlas, a la velocidad del disco: con muchos terabytes tarda horas, y
   hasta entonces no sirve cintas.  Si la copia se hizo con el servidor en
   marcha, la alerta `server.unclean_stop` de ese primer arranque es normal.
8. **Las cintas retenidas** (la web, Volumenes retenidos): son las que un
   trabajo escribia en el momento de la copia.  Ese trabajo ya no existe para el
   servidor: devolver cada una a su ultimo fichero confirmado
   (`ETAPE_ADMIN_GUIDE.md`, 6.5).
9. Con `ha`: arrancar primero un nodo y, cuando sirva, el otro.  Una copia de
   `etape_backup.py` no dice que nodo servia, y sirve el primero que arranque.
   En una instantanea si lo dice: arrancar antes ese nodo o, si ya no existe,
   hacer la toma en el otro (`ETAPE_ADMIN_GUIDE.md`, 4.4).

### 8.6 Que mirar en z/OS y en RMM despues

Lo que se escribio despues de la copia no esta en las cintas restauradas, pero
z/OS y RMM creen que si.  Antes de volver a lanzar los trabajos:

1. **Librerias de RMM: lanzar `SCRFULL`** (seccion 4, punto 4).  El estado de
   scratch de la copia es anterior al de RMM: los volumenes que RMM
   devolvio a scratch despues no estan en ella.
2. **Buscar los data sets escritos despues de la copia** (si se hizo de una
   instantanea, despues de la instantanea).  Con el dia de la copia, en la hora de
   z/OS (el nombre de la copia es la hora UTC); RMM da los que se escribieron por
   ultima vez ese dia o despues:

   ```
   RMM SEARCHDATASET OWNER(*) WRITEDATE(START(2026/365)) LIMIT(*)
   ```

   De esos, los que estan en volumenes de ETAPE **no estan en su cinta**, o lo
   que hay en ella es lo de antes (los del mismo dia de la copia, segun la hora).
   Hay que volver a crearlos con el trabajo que los hizo.  Los que ya no hagan
   falta, quitarlos del catalogo de z/OS.
3. **Los nuevos y los ampliados.**  La lista del punto 2 da tambien los data sets
   ampliados con `DISP=MOD`: conservan su fecha de creacion y en la cinta estan como
   eran antes de ampliarlos, asi que lo que falta es solo lo ultimo.  Para saber
   cuales son nuevos, la misma busqueda con `SINCE` y el dia *anterior* al de la
   copia, `RMM SEARCHDATASET OWNER(*) SINCE(2026/364) LIMIT(*)`: da los creados
   despues de la fecha que se dice, y los que no salgan en ella son los ampliados.
   En una cinta a la que un trabajo anadio ficheros, los anteriores siguen bien.
4. **Volumenes que eran scratch en la copia y ahora tienen datos para RMM**:
   en la copia estan vacios o con lo de antes.  Estan en la misma lista.  RMM no
   deja usarlos como scratch hasta que el los libere, y no hay que forzarlo.
5. **DFSMShsm**, si migra o hace copias en estas cintas: lo que movio despues de
   la copia no esta en ellas, y sus registros dicen que si.  Parar su reciclado y
   seguir el manual de IBM (*DFSMShsm Storage Administration*, el capitulo *Data
   recovery scenarios*).  No lanzar `AUDIT MEDIACONTROLS` sin haberlo leido: en
   una cinta de migracion escrita encima, IBM avisa de que quita todos los datos.
6. **Librerias stand-alone**: el catalogo (cuales son scratch) y las cintas
   son los de la copia.  Un volumen escrito despues puede figurar como scratch:
   marcarlo privado si se va a investigar.  El catalogo de z/OS puede seguir
   apuntando a data sets de esas cintas.

### 8.7 Si se pierde el disco entero y no hay nube

- **Con una copia**: es la restauracion de 8.5, en un disco o en una maquina
  nuevos, y luego 8.6.  Lo que se pierde es lo escrito desde la ultima copia: por
  eso conviene hacerla cada dia, y en otra maquina.
- **Con nube**: las cintas que llegaron a copiarse se rehacen desde el bucket
  (`ETAPE_ADMIN_GUIDE.md`, 4.3.3).  Los usuarios y la configuracion no estan
  alli: hace falta tambien esta copia.
- **Sin copia y sin nube**, las cintas no se pueden recuperar.  Antes de crear
  las librerias otra vez, sacar de RMM (o del catalogo de z/OS) la lista de los
  data sets que tenian, para volver a crearlos y quitar los demas del catalogo.
  Con las librerias nuevas, vacias, decidir en RMM que se hace con cada volumen:
  hasta que RMM no lo libere, no se vuelve a usar.

**Cambiar las claves y las contrasenas** si el disco, o la copia, puede estar en
otras manos (un robo, un disco que se devuelve sin borrar).  Todo esto estaba en
el:

| Que | Como se cambia |
|---|---|
| Las contrasenas de los usuarios | `python tools/etape_users.py --config FICHERO passwd NOMBRE`, una por una. |
| Las claves de servicio y las personales | `etape_users.py ... revoke-keys NOMBRE` y despues `key NOMBRE --file FICHERO`; las de `etape-tools`, en el fichero del token. |
| El token de la API (un servidor sin usuarios) | Con el servidor parado, quitar `etape-state/.etape-api-token` de la libreria principal: el arranque hace uno nuevo. |
| Las claves de los otros servidores (`etape-peers.json`) | Revocarlas en cada uno de esos servidores y registrarlos otra vez con la nueva. |
| El token de las metricas | Escribir otro en su `token_file`, y en el programa que las lee. |
| Los secretos de los avisos | Cambiarlos donde se reciben y en cada `secrets_file`. |
| La clave del almacen de la nube | Crear otra en el proveedor, ponerla en `credentials_file` y borrar la vieja. |
| El certificado de la API | Pedir otro con una clave nueva y revocar el viejo. |

Las cintas no van cifradas: quien tenga el disco puede leer sus datos.  Avisar
tambien a los duenos de esos datos.

### 8.8 Cada cuanto probar una restauracion

Una copia que nunca se ha restaurado no se sabe si sirve.  Probarla **cada tres
meses**, y despues de cambiar de version, de disco, de maquina o de manera de
hacer la copia:

1. En otra maquina, o en otra carpeta de esta:
   `python tools/etape_backup.py restore /mnt/nas/etape /prueba/etape --library LIB3490=/prueba/lib3490`
   (un `--library` por cada libreria con la ruta entera).
2. **Antes de arrancarlo**, en el `etape.json` de la prueba: con `cloud`, otro
   `prefix` (con el mismo, sus copias se mezclan con las buenas:
   `ETAPE_ADMIN_GUIDE.md`, 4.3.3); y quitar `alerts`, para que no avise a nadie.
3. `python tools/etape_backup.py verify /prueba/etape/etape.json`: 0.
4. Arrancarlo a mano con otros puertos (seccion 5, punto 3), sin z/OS, y mirar
   en la web que estan las librerias, los volumenes y los usuarios.
5. Apuntar cuanto tardo todo: es lo que se tardara el dia que haga falta.
