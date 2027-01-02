# Emuframe Tape Server (ETAPE): primeros pasos con la web

English: [ETAPE_WEB_GUIDE.en.md](ETAPE_WEB_GUIDE.en.md).

La web de administracion viene con el servidor de cintas: no hay nada mas
que instalar.  Muestra el estado del servidor, sus librerias, unidades y
volumenes, y deja hacer los cambios que permite el rol de cada usuario.
Todo lo que hace la web pasa por la API de administracion, que comprueba
cada peticion; la web nunca decide por su cuenta.

Las capturas son de la version 0.1.0, de un servidor de prueba con dos librerias y sin
z/OS conectado.  Las paginas de hoy tienen mas: **Alertas** y **Uso** en el menu, el
campo que busca una cinta, un paso mas en la Puesta en marcha.  Donde no coincidan,
vale el texto.

## 1. Abrir la web

- En la maquina del servidor: `http://127.0.0.1:3495/ui/` (el puerto es el
  de `--api-port`).
- Desde el PC del administrador, sin cambiar nada en el servidor (un
  servidor Linux no suele tener navegador): un tunel SSH,
  `ssh -L 3495:127.0.0.1:3495 usuario@servidor`, y en el navegador de ese
  PC `http://127.0.0.1:3495/ui/` mientras el tunel este abierto.  El
  instalador da esta orden ya rellena (en su resumen y en
  `NEXT_STEPS.txt`).
- En la red: el servidor arrancado con `--api-host`, un certificado
  (`--api-tls-cert` y `--api-tls-key`) y al menos un usuario; la direccion
  es entonces `https://<servidor>:3495/ui/`.  Como anadirlo al servicio
  instalado: `INSTALL.md`, 5.1 (systemd) y 5.3 (Windows).
- Idioma (espanol o ingles) y tema (oscuro o claro) en la cabecera; la web
  los recuerda en ese navegador.

## 2. Entrar

![Entrada](docs/web-guide/img/es-01-login.jpg)

- **Con usuarios** (lo normal): usuario y contrasena.  El primer usuario,
  un administrador de seguridad, se crea en la maquina del servidor:
  `python tools/etape_users.py --config CONFIGURACION.json add NOMBRE --role
  admin-seguridad --own` (`CONFIGURACION.json`, el fichero de configuracion del
  servidor; o la variable `ETAPE_CONFIG`).  La instalacion guiada ya lo
  hace, y si se pidio, tambien un usuario de operacion (`operador` y
  `admin-librerias`): el administrador de seguridad no toca cintas, y para
  trabajar con librerias y volumenes se entra con ese otro usuario.
- **La primera vez**, si la contrasena la puso otra persona (el que creo el
  usuario o el que la restablecio), la web pide elegir una nueva antes de nada.
  Lo mismo si ha caducado (`ETAPE_ADMIN_GUIDE.md`, 7.2.1).
- **Sin usuarios todavia**: el nombre del operador y el token de la API
  (el fichero `.etape-api-token` de la carpeta `etape-state` de la
  libreria principal).  Solo para una instalacion local de una persona.
- La sesion vive solo en esa pestana: acaba al cerrarla, al salir, poco
  antes de los 30 minutos sin actividad (la web la cierra a los 28:50 de
  la ultima entrada) o a las 12 horas.  La actividad es la del usuario
  (teclado, raton, rueda, pantalla tactil), no los datos que la web pide
  sola cada pocos segundos: 2 minutos antes de cerrarla (a los 26:50) la
  web avisa, con un boton para seguir; lo que no se haya guardado en un
  dialogo abierto se pierde.  El final de las 12 horas llega aunque la sesion este en uso, y
  sin ese aviso: hay que volver a entrar.  Una pestana duplicada lleva la
  misma sesion: la actividad en cualquiera de las dos cuenta para ambas.
  Cinco intentos fallidos seguidos bloquean el usuario 15 minutos desde
  esa direccion.

Lo que se ve y se puede hacer depende de los roles del usuario
(`ETAPE_ADMIN_GUIDE.md`, 7.3).  Una pagina sin permiso lo dice, y donde
falta un permiso la web dice que rol hace falta; la API rechaza la
peticion aunque se mande a mano.

## 3. Puesta en marcha

![Puesta en marcha](docs/web-guide/img/es-02-setup.jpg)

La primera pagina que conviene mirar en una instalacion nueva.  Comprueba
cada paso con lo que dice el servidor en ese momento (se refresca cada
pocos segundos) y dice que falta y donde se hace:

1. **El servidor esta listo**: puede servir cintas (`/api/v1/ready`) y dice
   donde escucha a z/OS (la direccion y el puerto de ETP2).  Si hay
   librerias sin servicio (abajo, 5), las nombra.  Si solo escucha en 127.0.0.1 y z/OS no esta conectado, el
   paso falla: z/OS no podria conectar nunca (arrancarlo con
   `--host 0.0.0.0` o la direccion que da a z/OS).  Con z/OS conectado
   por un reenvio de ese puerto, el paso esta hecho y lo dice.
2. **Entrada con usuarios**: ya no se usa el token unico.
3. **Usuario para operar**: algun usuario activo con `operador` o
   `admin-librerias`, aparte de la cuenta de las herramientas.  Si no lo
   hay, un enlace abre Usuarios con esos dos roles ya marcados.
4. **Librerias con volumenes**.
5. **Espacio en disco** de las carpetas de las librerias.
6. **z/OS conectado**: la sesion de control de ETAPESRV abierta (con
   varios sistemas, cada uno).  Mientras no lo esta, la lista de lo que
   hay que comprobar: con la instalacion guiada, primero
   `NEXT_STEPS.txt` de su carpeta `zos` (el IODF y el mapa de
   dispositivos, SMS y DFSMSrmm, el trabajo ETAPEINS y el
   cortafuegos); despues `S ETAPESRV` (`ETAP005I`) y `F ETAPESRV,ACTIVATE`
   (`ETAP014I`, `ETAP010I`), con sus mensajes en SYSLOG (ruta 11);
   `SERVERIP` y `SERVERPORT` de ETAPECFG, la direccion y el puerto de este
   servidor; el cortafuegos, que deja entrar ese puerto desde z/OS;
   `SYSTEM=`, uno de los sistemas del servidor; y que quieren decir
   `ETAP013E` (sin conexion TCP: las comprobaciones de arriba y otro
   ACTIVATE; con `AUTOACT=YES` sale `ETAP765W`, y no hay que hacer nada
   mas: ETAPE lo intenta cada 30 segundos y conecta solo) y `ETAP592E`
   (el servidor rechazo la sesion: `SYSTEM=`, o `addresses` en
   `etape.json`).
7. **Unidades en servicio**: las unidades con su sesion, abiertas por el
   `ACTIVATE` de ETAPESRV.
8. **Primer trabajo con cinta**: hecho mientras algun volumen tiene datos
   o esta montado.  Si no, queda sin comprobar (no pendiente): la cinta
   de la prueba puede haber vuelto ya a scratch.  Con la instalacion
   guiada, la pagina ensena `ETAPTEST.jcl`, el trabajo de prueba que dejo
   el instalador en su carpeta `zos`: escribe y lee una cinta scratch en
   el esoterico de ETAPE (`INSTALL.md`, 6).

Desde esta pagina no se cambia nada.  Mientras falten pasos, el Resumen lo
dice en ambar ("Instalacion: N de M pasos"), con un enlace a esta pagina.
Cuando una cinta ya tiene datos, los pasos que dependen del dia a dia
(z/OS sin conectar, unidades sin sesion, el disco o las scratch) dejan
de contar ahi: tienen su propio aviso o recuadro.  Con el token unico, los
dos pasos de usuarios (2 y 3) se ven aqui pero no cuentan en ese aviso.

![ETAPECFG para estas librerias](docs/web-guide/img/es-03-setup-etapecfg.jpg)

Debajo, el ETAPECFG.  Con la instalacion guiada, **el de esta
instalacion**: el que escribio el instalador en su carpeta `zos` y que el
trabajo ETAPEINS copia a `hlq.ETAPE.CONFIG(ETAPECFG)`; ese es el que vale y
no hace falta otro.  Si las librerias han cambiado desde la instalacion,
la pagina lo avisa (cambiar `UNITS=` con ETAPESRV parada) y ensena debajo
el que corresponde a las librerias de ahora.

Sin el fichero del instalador, **ETAPECFG para estas librerias**: los
rangos `UNITS=` de cada libreria, con `LIBRARY`, `MEDIANAME`, `MODE` y
`DRIVETYPE`, un bloque por sistema z/OS con su `SYSTEM=`, y `SERVERPORT`
y, si el servidor escucha en una IPv4 concreta, `SERVERIP` ya rellenos,
listos para copiar en el miembro ETAPECFG de z/OS (`ETAPE_ADMIN_GUIDE.md`,
seccion 3).  Lo que el servidor no sabe va como comentario: `SERVERIP` si
escucha en todas las direcciones y, en una libreria SMS, `SCRPOOL`.  Hay
que rellenarlo y quitar el `*`; sin ellos el `ACTIVATE` se rechaza, de
modo que un ETAPECFG a medias no llega a funcionar con un valor
equivocado.  `MEDIANAME` es el de RMM: comprobarlo.

## 4. Resumen

![Resumen](docs/web-guide/img/es-04-overview.jpg)

El estado del servidor de un vistazo: librerias, unidades, sesiones,
volumenes montados y retenidos, espacio en disco, reinicio pendiente,
conexion con z/OS (con varios, cuantos estan conectados y cuales no),
alertas activas (8) y cuanto lleva en marcha; los volumenes scratch por tipo
de unidad y medio (una cinta de una 3590 no sirve a una 3490E: nunca se
suman); y la tabla de librerias con sus volumenes por estado y el disco.

Los avisos salen arriba:

- **Instalacion: N de M pasos** (ambar), mientras falte algun paso de
  Puesta en marcha (los del dia a dia no, una vez que una cinta tiene
  datos), con su enlace.
- **Disco**: amarillo al 85 % usado, rojo al 95 % (por defecto).  Si la configuracion
  pide no dar cintas scratch nuevas desde un porcentaje (`refuse_scratch_percent`,
  `ETAPE_ADMIN_GUIDE.md`, 4.3.1), un aviso rojo dice que librerias ya no las dan, lo que
  les queda libre y hasta cuanto hay que bajar.  Se quita solo al liberar espacio.
- **Pocas scratch** (librerias stand-alone): amarillo cuando un medio
  baja de su umbral (por defecto el 10 % de sus volumenes, al menos 2),
  tambien a 0 si otro medio de la libreria tiene scratch (un montaje
  scratch toma cualquiera de sus volumenes scratch, sea del medio que
  sea); rojo cuando a la libreria no le queda ninguna en ningun medio
  (tambien una libreria aun sin volumenes), porque un trabajo que pida
  una scratch acabaria con `ETAP522E` (ningun aviso con todos los
  umbrales de la libreria a 0).  El aviso lleva a
  "Anadir volumenes" de esa libreria; el umbral se cambia en Modificar
  (`ETAPE_ADMIN_GUIDE.md`, 6.4).  En una libreria de SMS el aviso es el
  de OAM.
- **Librerias sin servicio** (abajo, 5): cuales, por que y desde cuando, con el
  enlace a la pagina que dice que hacer.
- **Reinicio pendiente** (abajo, 5).

## 5. Librerias

![Una libreria](docs/web-guide/img/es-05-library.jpg)

La pagina de cada libreria: su tipo y modo, las unidades (sin sesion,
listas, con volumen; z/OS solo puede montar en una con sesion, que abre
ETAPESRV en su ACTIVATE), los volumenes por estado, la capacidad de cada
medio (la de IBM o la que se le dio), la carpeta de imagenes y su espacio
en disco; y la lista de volumenes, con filtro por estado y prefijo.  "Que
significa cada estado", encima de cada lista, lo explica (tambien en las
demas paginas con estados).  Tambien:

- desde que porcentaje de disco la libreria deja de dar cintas scratch nuevas, si la
  configuracion lo dice, y si ahora no las da;
- la **comprobacion periodica** de sus imagenes (`image_scrub`, `ETAPE_ADMIN_GUIDE.md`,
  6.5): cada cuanto se lee cada una, cuantas se han leido y cuantas no, la que lleva mas
  tiempo sin leerse, si va con retraso, y la ultima que no era la que se escribio.
  Apagada, lo dice;
- **Ver la cuarentena** (abajo), con `operador`, `admin-librerias` o `auditor`.

Segun el rol:

- `admin-librerias`: crear, modificar y eliminar librerias, y anadir
  volumenes.  Al crear una, la capacidad de cada medio es la de IBM salvo
  que se escriba otra (en MB, como la escribe IBM), y su sistema z/OS es
  el unico del servidor o uno que se elige (una stand-alone puede ser de
  varios).  Anadir volumenes vale al momento; crear, modificar o eliminar
  una libreria, en el siguiente arranque del servidor.
- `operador`: en una libreria stand-alone, devolver un volumen a scratch;
  volver atras, liberar y sustituir volumenes retenidos (abajo); comprobar
  una imagen.  En cualquiera, recuperar de la cuarentena una cinta devuelta a
  scratch por error (abajo).
- `admin-librerias` y `auditor` tambien pueden comprobar una imagen.

**Una libreria sin servicio.**  La carpeta de red de una libreria puede faltar
cuando arranca el servidor.  Las demas se sirven igual, y esa entra sola cuando su
carpeta vuelve.  Mientras, su nombre lleva debajo "Sin servicio" y el motivo, y su
pagina dice desde cuando y que hacer:

- *su carpeta no contesta o no esta*: mirar el NAS, la red y el permiso de la
  cuenta del servicio;
- *el recurso de red no esta montado en su carpeta*: montarlo;
- *su carpeta contesta, pero esta vacia*: esperar a que el NAS monte su disco.  Solo si
  la libreria es nueva, crear en ella la carpeta `etape-state`;
- *la tiene otro servidor*: pararlo, si la tiene que servir este.  Si acabo sin
  soltarla, reiniciar este cuando el servidor de ficheros haya soltado su bloqueo, no
  antes (la pagina dice cuanto tarda);
- *no se ha podido abrir*: corregir lo que dice el servidor.

En z/OS los trabajos que piden sus cintas esperan (`ETAP633I`), y los que piden una
scratch suya fallan (`ETAP213E`).  En la pagina se ve lo que dice la configuracion, no
el estado de sus volumenes, y no se le pueden anadir.  "Modificar" vale, menos donde
esta la carpeta.  Sus volumenes retenidos no se cuentan: Retenidos, Resumen y Servidores
dicen "No se sabe de LIB3490 (sin servicio)" o, si otras tienen alguno, "sin contar
LIB3490".  Tampoco sale en la tabla de Nube, que la nombra en un aviso.  Todo, en
`ETAPE_ADMIN_GUIDE.md`, 4.3.2.

**Devolver a scratch** (stand-alone): si el volumen tiene datos (PRIVATE)
o no se sabe (UNKNOWN), hay que escribir su VOLSER para confirmarlo.
Antes, descatalogar en z/OS los data sets de esa cinta (por ejemplo
`DELETE dsn NOSCRATCH` de IDCAMS): el catalogo seguiria apuntando a una
cinta vacia.  La imagen va a la cuarentena de la libreria y se borra
pasados los dias de cuarentena del servidor, o se queda alli hasta que se
borre a mano si el servidor no tiene ese plazo.

**La cuarentena** ("Ver la cuarentena", en la pagina de la libreria): lo que
habia en los volumenes antes de volver a scratch, de sustituirse o de volver
atras.  De cada carpeta, el volumen, por que esta alli, desde cuando, el
primer data set (los 17 ultimos caracteres de su nombre, los de la etiqueta),
lo que ocupa y cuando se borra, o por que no se borra.  Encima, lo que ocupa
todo y el ultimo borrado.  Se filtra por un VOLSER entero.

**Recuperar una cinta devuelta a scratch por error**, con `operador`, mientras
siga en esa lista: "Recuperar" en su fila.  La web lee la cuarentena y el
volumen, sin cambiar nada, y ensena:

1. lo que hay ahora en el volumen y lo que vuelve: la carpeta (si hay varias se
   elige), su huella y sus ficheros con sus nombres;
2. los mandatos de RMM que hay que dar **antes** en z/OS, si la libreria es de RMM,
   con una casilla para decir que ya estan dados;
3. los de **despues** (el catalogo y los dias que hay que guardarla), para copiarlos.

Se confirma escribiendo el VOLSER.  El servidor lee la imagen entera, la pone en su
sitio y el volumen queda PRIVATE; lo que tuviera va a su vez a la cuarentena: no se
borra nada.  Lo que no se puede recuperar no se ofrece, y dice por que: la cinta esta
montada, un trabajo ya ha escrito en ella, su imagen no es la de su diario.  Lo que se
sustituyo, se libero o se guardo al volver atras se ve en la lista, pero no vuelve.  Si
la imagen aun no ha ido a la cuarentena, no hay nada que recuperar: la web da el mandato
que saca el volumen de scratch en RMM.  Todo, en `ETAPE_ADMIN_GUIDE.md`, 6.3.1.

**Comprobar la imagen** (el menu de cada volumen): el servidor lee la
imagen entera y la compara con la huella confirmada de su diario.  Si no
coinciden, el siguiente montaje rechaza el volumen; si esta montado o
nunca se monto, no se lee.  No cambia nada.

**Retenidos** (los volumenes que esperan una decision tras un fallo): de
cada uno, su estado, el motivo y que hacer, en palabras.

- **Volver atras**: tras una escritura cortada, devuelve el volumen a su
  ultimo fichero confirmado (tambien en una libreria de RMM).  Primero lee
  la imagen y ensena que ficheros quedan, que se pierde y que habra que
  hacer en RMM; si no es seguro, dice por que y no cambia nada.  Hay que
  marcar que el trabajo que escribia ya acabo, aceptar los ficheros que
  ese trabajo estaba pisando, si vuelven, y escribir el VOLSER.  La
  imagen cortada se guarda en la cuarentena (`ETAPE_ADMIN_GUIDE.md`, 6.5).
- **Liberar**: cuando el servidor lo propone, lee la imagen entera y, si
  es la ultima confirmada, la devuelve a servicio sin perder nada (tambien
  en una libreria de RMM).  Si hubo escrituras sin confirmar, hay que
  marcar que el trabajo que escribia ya acabo: lo escrito despues de la
  ultima confirmacion se descarta.
- **Sustituir** (stand-alone): una imagen nueva en blanco; la que tenia va
  a la cuarentena y se pierde para z/OS.  Alli se guarda los dias que diga
  la configuracion o, sin ese limite, hasta que se borra a mano.  Hay que
  escribir el VOLSER.  En un `RECOVERY` o un `REJECTED` se ofrece junto a
  volver atras y liberar: es la salida cuando el servidor rechaza las dos.
- **En una libreria de RMM** el volumen se sustituye cuando RMM lo libera,
  y la imagen vieja se guarda igual.  Un `DIRTY`, sin pedirlo.  Un
  `REJECTED` o un `RECOVERY`, con **Sustituir con RMM** (hay que escribir
  el VOLSER); la lista dice quien lo pidio y en que paso esta, y **Cancelar
  la orden** lo deja como estaba mientras RMM no lo haya liberado
  (`ETAPE_ADMIN_GUIDE.md`, 6.5).
- Si queda algo por hacer en RMM, el dialogo ensena al acabar los mandatos
  exactos, para copiarlos, y que mirar antes.  Hay que copiarlos entonces:
  despues solo los encuentra quien ve **Cambios**.
- Un enlace abre la **Auditoria** de ese volumen.

Cada cambio se revisa antes de mandarlo (que se pide y a que ruta de la
API) y su resultado queda en **Cambios**.

**Reinicio pendiente.**  Lo que espera al arranque del servidor (crear,
modificar o eliminar una libreria) lo dice la cabecera.  Su desplegable
"Como aplicar" da el orden seguro: sin trabajos de cinta en las unidades
de ETAPE; `F ETAPESRV,DEACTIVATE` (`ETAP011I`); reiniciar el servidor de
cintas (la orden de esta instalacion, si el instalador la guardo:
`systemctl restart etape-server`, o `-Stop` y `-Start` de la tarea de
Windows); esperar a que este listo (el primer paso de Puesta en marcha); y
`F ETAPESRV,ACTIVATE` (`ETAP010I`).  Si cambian las unidades, el tipo de
unidad, el modo, los sistemas o las librerias, ademas `P ETAPESRV` despues
del DEACTIVATE, el cambio de ETAPECFG con ETAPESRV parada (`UNITS=`,
`DRIVETYPE=`, `MODE=STANDALONE` o `LIBRARY=`/`MEDIANAME=`/`SCRPOOL=`) y
`S ETAPESRV` (`ETAP005I`) antes del ACTIVATE (`ETAPE_ADMIN_GUIDE.md`, 2.3).
Una unidad nueva necesita tambien su sitio en el IODF (`INSTALL.md`, 2.1).
Cuando ninguna libreria cambia nada de ETAPECFG, el desplegable lo dice y lleva al
reinicio planificado (abajo), que no necesita ese orden.  Si se han cambiado las
direcciones o el TLS de un z/OS (`systems`), comprobar antes que valen para como se
conecta ahora: si no, el servidor lo rechaza al volver (`ETAPE_ADMIN_GUIDE.md`, 4.2.1 y
4.5.2).

**Reinicio planificado.**  En **Servidores**, "Reiniciar o parar", con el rol
`admin-seguridad` y si el servidor no es de un par de nodos.  El servidor espera a
que no haya ninguna cinta montada, acaba en orden y vuelve a arrancar: ningun trabajo
falla ni hay que hacer nada en z/OS.

- Antes de pedirlo, la web pregunta al servidor si puede: cuanto faltaria, quien lo
  arranca otra vez y cuantas cintas hay montadas.  Lo que lo impide (la configuracion
  guardada no vale) no deja pedirlo.  Lo que es un riesgo (no consta que nadie lo
  arranque otra vez, tardaria demasiado, hay cambios que piden parar ETAPESRV) se
  explica y hay que aceptarlo.  Una parada se puede pedir tambien con una configuracion
  que no vale: la web avisa de que despues no arrancaria.
- Se elige reiniciar, o parar y dejarlo parado; cuantos minutos esperar (10 si no se
  cambia); y, si siempre hay alguna cinta montada, los segundos que esperan los montajes
  nuevos en cada intento.  Si el plazo acaba con cintas montadas, o con una orden de la
  API en curso, no se fuerza nada: el servidor sigue como estaba.
- Mientras espera lo dice un aviso en todas las paginas, para todos los usuarios.  En
  Servidores se ve quien lo pidio, hasta cuando espera, que cintas y en que unidades, y
  "Cancelar el reinicio".  Los trabajos y los usuarios, con `operador`,
  `admin-librerias` o `auditor`: son los que ven la auditoria.
- Mientras el servidor no esta, la web lo dice y sigue sola cuando vuelve: la sesion
  sigue valiendo.  Si pasan 30 segundos y no ha vuelto, el aviso es rojo: los montajes que
  se piden entonces fallan.  Si dejo de contestar con cintas montadas, la web no sabe si es
  el reinicio o un fallo, y lo dice.
- **Una parada** deja el servidor parado: los montajes que z/OS pida entonces fallan a
  los 30 segundos.  Un contenedor de Docker vuelve a arrancar solo si su politica de
  reinicio no es `no`.
- No pedirlo durante la expiracion de RMM (EXPROC).  Todo, en `ETAPE_ADMIN_GUIDE.md`, 2.4.

**Buscar una cinta.**  El campo de la cabecera, en todas las paginas (en una
pantalla estrecha, debajo de ella): de una a seis letras del VOLSER, y salen las
cintas que empiezan asi, de todas las librerias, con su libreria y su estado.  Se
baja a ellas con las flechas, y Intro abre la **ficha**.  Si una libreria no esta en
servicio, lo dice: puede faltar algo suyo.

**La ficha de una cinta.**  Se llega tambien desde cualquier lista que muestre su
VOLSER, y tiene su propia direccion.  Dice su estado y lo que significa, lo que se
puede hacer con ella (los mismos botones que en su libreria o en Retenidos, segun
los roles), la unidad que la tiene o la espera y que hace, cuanto ocupa y cuanto le
cabe, la ultima comprobacion de su imagen, los ficheros que hay en ella, sus
ultimos montajes, sus copias en la nube y sus imagenes en cuarentena.

- Los ficheros y los montajes salen de la auditoria: hace falta `operador`,
  `admin-librerias` o `auditor`.  Si no llega a cuando se empezo a escribir en la cinta,
  la ficha dice que puede haber otros anteriores, y que meses faltan si es por eso.
- Si su imagen no esta en la carpeta de la libreria, lo avisa: sin ella la cinta no se
  puede montar.
- De lo que no se sabe dice por que: la libreria no esta en servicio, su carpeta no
  contesta, o no quedo tiempo para mirarlo, y se vuelve a pedir solo.
- Solo se refresca sola mientras la cinta esta en uso, o si el servidor no contesto; si
  no, con **Actualizar**.

**Unidades.**  Bajo la rejilla, una tabla dice que hace cada unidad: el trabajo, su
paso y su data set, si lee o escribe, cuanto lleva y desde cuando.  Primero, las que
esperan una cinta y por que, y las que han visto rechazado su montaje.  La flecha de
cada fila abre el resto: el usuario, el JOBID, los ficheros que ha abierto y la cinta
de antes.  Se busca por unidad, VOLSER o trabajo.

- Una unidad lista y sin nada que hacer esta solo en la rejilla; en la tabla sale si
  se busca por su numero o se elige "Lista".
- El trabajo no se sabe hasta que abre el primer fichero.  Si el montaje sigue otro
  que se corto, el que se ve es el ultimo que se conoce, y se dice.
- Los bytes son los que mueve z/OS, sin comprimir.

**Totales de una libreria.**  En su pagina, **Ver los totales**: cuantos volumenes y
cuanto ocupan por estado, las cintas mas grandes, las que llevan mas tiempo sin
usarse y lo que crece cada dia (los ultimos 31, en UTC).  El servidor los mira como
mucho cada 5 minutos.

**Uso** (con `operador`, `admin-librerias` o `auditor`).  Quien ha usado las cintas y
cuanto: montajes, tiempo de unidad y datos, sumados por trabajo, usuario, sistema,
libreria, unidad, volumen, dia (UTC) o JOBID, y por dos de ellos a la vez.  Se elige entre
que dias y de quien (nombres exactos) y se pulsa **Hacer el informe**: no se hace ni se
refresca solo, porque el servidor lee la auditoria de esos dias, 5 segundos como mucho.
Si no llega a todos lo dice, y hay que pedir menos dias; si falta un mes archivado, dice
cual (`ETAPE_ADMIN_GUIDE.md`, 8.4).  Cuenta los montajes que acabaron desde que el
servidor los apunta; si el primero es posterior al dia que se pide, lo dice.

**Auditoria** (con `operador`, `admin-librerias` o `auditor`): los ficheros que se
abrieron y se cerraron, los montajes que se rechazaron y, en `USE`, cada montaje que
acabo: cuanto estuvo en la unidad, cuantos ficheros abrio, cuanto leyo y escribio y cuanto
crecio su imagen. Se filtra por volumen, unidad, trabajo, data set, libreria, suceso y,
con varios z/OS, sistema.  **Cambios** es el diario de administracion: quien pidio cada
cambio y, si fue con una clave de API, con cual; se filtra por quien lo hizo, por el
metodo y por si se acepto o se rechazo.  En las dos:

- Lo que se escribe es exacto; con un `*` al final, los que empiezan asi.
- Primero los mas recientes o, con **Orden**, los mas antiguos.
- **Ver mas antiguos** (o mas recientes) trae los siguientes, sin repetir ni saltar
  ninguno aunque lleguen otros.  Desde entonces la lista esta quieta, hasta
  **Volver a los mas recientes**.
- Una busqueda se para a los 2 segundos: lo dice, y **Seguir buscando** continua.
- Dice en que meses de los pedidos no puede buscar: se archivaron y su fichero
  ya no esta en el servidor, o esta danado (`ETAPE_ADMIN_GUIDE.md`, 8.4).

**Descargar**, en Auditoria, Cambios, Uso y los volumenes de una libreria: todo lo
que cumple los filtros de la pagina, no solo lo que se ve.  En CSV con comas, en CSV
con punto y coma (el que espera una hoja de calculo en espanol) o, menos en Uso, en
JSON.  Se puede seguir trabajando mientras llega, y **Dejarlo**.  Un fichero que se
corta no se guarda: se dice y se puede pedir otra vez.  El servidor envia dos a la
vez como mucho; si esta ocupado, dice a que hora lo vuelve a pedir.  Tambien dice que
meses faltan, si su fichero archivado no esta en el servidor o esta danado.  Uso no da
fichero de un informe que no esta entero, o de mas de 1.000 filas.  Cerrar la sesion
corta lo que este llegando.

Otras paginas: **Configuracion** (la
configuracion guardada y lo pendiente de reinicio), **Nube** (solo en un
servidor que la usa: como van las copias de cada libreria, lo que esta en
curso y la cola; con `operador` o `admin-librerias`, parar las copias y
reanudarlas; y, en el menu de cada volumen, copiarlo, traerlo o quitarlo del disco:
`ETAPE_ADMIN_GUIDE.md`, 4.3.3), **Sistemas** (con varios z/OS) y
**Servidores** (este servidor, con su nombre, sus alertas y hasta cuando valen sus
certificados, y otros servidores ETAPE registrados).  De un certificado cuyo fichero no
vale, si sigue el de antes, o si hasta arreglarlo fallan las copias a la nube o las
alertas de un destino.

**Si z/OS viene cifrado** (Sistemas; `ETAPE_ADMIN_GUIDE.md`, 4.5.2).  Si ningun sistema usa
TLS, una linea lo dice, y no es un defecto: es lo normal en una red propia.  Si alguno
lo usa, cada fila dice cuantas de sus sesiones van cifradas y cuantas no, y si para
ese sistema es obligatorio.  Debajo, el certificado del servidor y hasta cuando vale,
las autoridades que admite, y de cada sistema los nombres admitidos, el certificado que
mostro y el ultimo rechazo, con su hora y su direccion.

**Fechas y enlaces.**  Auditoria y Cambios se pueden pedir desde un dia hasta
otro, los dos incluidos, en la hora de quien mira.  En Auditoria cuenta la hora en
que el servidor recibio cada registro: si z/OS lo envio mas tarde (la red caida,
el servidor parado), la hora de la lista puede ser de un dia anterior.  Los
filtros de una lista y su pagina estan en la direccion del navegador: al volver
atras siguen puestos, y copiar la direccion y enviarla a otro usuario le ensena la
misma lista, con su propio usuario y sus roles (y, si hay fechas, con los dias de su
propio reloj).

## 6. Mis claves de API

![Crear una clave](docs/web-guide/img/es-06-key-make.jpg)

Para los scripts y herramientas de cada usuario, sin repartir la clave del
servidor.  Desde el icono de la cabecera (junto a la contrasena):

1. **Crear una clave**: un nombre (para que es), su validez, 30, 90, 180
   o 365 dias, y la contrasena otra vez.  Se revisa y se confirma.
2. La clave se muestra **una sola vez**: copiarla en ese momento al gestor
   de secretos del script.  El servidor guarda solo su resumen SHA-256 y
   no puede volver a mostrarla.

![La clave, una sola vez](docs/web-guide/img/es-07-key-shown.jpg)

3. El script la manda en cada peticion: `Authorization: Bearer <la clave>`.
   Entra con los mismos roles que su usuario.

![Mis claves de API](docs/web-guide/img/es-08-keys.jpg)

La lista dice cuando se creo cada clave, su ultimo uso y cuando caduca.
**Revocar** la anula al momento.  Una clave caducada se rechaza y sigue en
la lista hasta revocarla.  Solo se crean desde una sesion con usuario y
contrasena (nunca con otra clave), como mucho 10 vigentes por usuario.

## 7. Usuarios

![Usuarios](docs/web-guide/img/es-09-users.jpg)

Solo para el `admin-seguridad`: crear usuarios, cambiar sus roles,
ponerles una contrasena nueva (la cambian en su siguiente entrada),
desbloquearlos, ver sus claves con su ultimo uso y revocar una o todas, y
desactivarlos (un usuario no se borra: su historia queda en Cambios).  El
servidor no deja quitar el ultimo administrador de seguridad activo.  Cada
usuario cambia su propia contrasena desde la cabecera.

- **Despues de instalar**: si el instalador no hizo el usuario de
  operacion, crearlo aqui con los roles Operador y Administrador de
  librerias (el paso "Usuario para operar" de Puesta en marcha abre el
  dialogo con ellos ya marcados).
- **La cuenta de las herramientas** (`etape-tools` en la instalacion
  guiada) sale marcada como "Herramientas del servidor": las herramientas
  de la maquina del servidor (`tools/etape_standalone.py`,
  `tools/etape_diag.py`...) entran con su clave, que no caduca.  Antes de
  desactivarla o de revocar sus claves la web avisa: dejarian de
  funcionar (401) hasta darle otra clave en la maquina del servidor
  (`ETAPE_ADMIN_GUIDE.md`, 7.4).

## 8. Alertas

Lo que necesita a alguien ahora: una libreria sin servicio, una carpeta que no contesta,
un disco o las scratch que se acaban, un volumen retenido, un z/OS que perdio la
conexion...  Todas, con lo que hay que hacer en cada una: `ETAPE_ADMIN_GUIDE.md`, 8.3.  El
numero de alertas activas esta en la cabecera, en todas las paginas, y en el Resumen; los
dos abren esta pagina.

- **Activas ahora**: cada una con su gravedad, que pasa, su libreria o su sistema, y
  desde cuando.  Debajo de su titulo, el texto del servidor, siempre en ingles, que es
  el de su log y el de los mensajes.  Su enlace abre la pagina donde se atiende.  Una
  alerta termina sola cuando se arregla su causa: no hay nada que cerrar.  Debajo, que
  significa y que hacer.  De una que la web no conoce (un servidor mas nuevo) se ve solo
  el texto del servidor.
- **Terminadas**: las 100 ultimas desde que arranco el servidor, y cuanto duro cada una.
- **Destinos**: a quien se avisa ademas de esta pagina, si funciona, el ultimo error y
  lo que espera.  No hace falta ninguno: sin ellos las alertas solo estan aqui, en el log
  y en las metricas.  Se cambian en el fichero de configuracion del servidor y valen al
  reiniciarlo.  Si ademas se les dice cada cierto tiempo que el servidor vive
  (`heartbeat_minutes`), la pagina dice cada cuanto: quien deja de recibirlo sabe que esta
  parado.
- **Enviar una prueba**, con `operador` o `admin-librerias`: una alerta marcada como
  prueba va a ese destino, una cada 10 segundos.
- **Ultimas entregas**: las 50 ultimas.  **Entregada** quiere decir que el destino lo
  dijo.  **Enviada, sin acuse de recibo**, que un syslog por UDP o TCP nunca lo dice:
  mirar el recolector.
- Si la pagina dice que las alertas no son de ahora, el servidor no las mira desde hace
  un rato: ver su log.  Si no contesta en absoluto, tampoco se envia ninguna alerta: un
  servidor muerto no avisa (`ETAPE_ADMIN_GUIDE.md`, 8.2 y 8.3).

## 9. Si algo no cuadra

- La cabecera dice cuando llegaron los ultimos datos; sin respuesta de la
  API lo avisa y guarda lo ultimo que vio.
- Cada pagina muestra el error del servidor tal como llega.
- Si z/OS no conecta: el paso "z/OS conectado" de Puesta en marcha y la
  tabla de mensajes de `INSTALL.md`, 6.1.
- Para soporte, el paquete de diagnostico: `python tools/etape_diag.py`
  (`ETAPE_ADMIN_GUIDE.md`, 8.1).
