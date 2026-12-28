# Emuframe Tape Server (ETAPE): primeros pasos con la web

English: [ETAPE_WEB_GUIDE.en.md](ETAPE_WEB_GUIDE.en.md).

La web de administracion viene con el servidor de cintas: no hay nada mas
que instalar.  Muestra el estado del servidor, sus librerias, unidades y
volumenes, y deja hacer los cambios que permite el rol de cada usuario.
Todo lo que hace la web pasa por la API de administracion, que comprueba
cada peticion; la web nunca decide por su cuenta.

Las capturas son de un servidor de prueba con dos librerias y sin z/OS
conectado.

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
  admin-seguridad` (`CONFIGURACION.json`, el fichero de configuracion del
  servidor; o la variable `ETAPE_CONFIG`).  La instalacion guiada ya lo
  hace, y si se pidio, tambien un usuario de operacion (`operador` y
  `admin-librerias`): el administrador de seguridad no toca cintas, y para
  trabajar con librerias y volumenes se entra con ese otro usuario.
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

1. **El servidor esta listo**: tiene todas sus librerias abiertas
   (`/api/v1/ready`) y dice donde escucha a z/OS (la direccion y el puerto
   de ETP2).  Si solo escucha en 127.0.0.1 y z/OS no esta conectado, el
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
   ACTIVATE) y `ETAP592E` (el servidor rechazo la sesion: `SYSTEM=`, o
   `addresses` en `etape.json`).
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
conexion con z/OS y cuanto lleva en marcha; los volumenes scratch por tipo
de unidad y medio (una cinta de una 3590 no sirve a una 3490E: nunca se
suman); y la tabla de librerias con sus volumenes por estado y el disco.

Los avisos salen arriba:

- **Instalacion: N de M pasos** (ambar), mientras falte algun paso de
  Puesta en marcha (los del dia a dia no, una vez que una cinta tiene
  datos), con su enlace.
- **Disco**: amarillo al 85 % usado, rojo al 95 % (por defecto).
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
- **Reinicio pendiente** (abajo, 5).

## 5. Librerias

![Una libreria](docs/web-guide/img/es-05-library.jpg)

La pagina de cada libreria: su tipo y modo, las unidades (sin sesion,
listas, con volumen; z/OS solo puede montar en una con sesion, que abre
ETAPESRV en su ACTIVATE), los volumenes por estado, la capacidad de cada
medio (la de IBM o la que se le dio), la carpeta de imagenes y su espacio
en disco; y la lista de volumenes, con filtro por estado y prefijo.

Segun el rol:

- `admin-librerias`: crear, modificar y eliminar librerias, y anadir
  volumenes.  Al crear una, la capacidad de cada medio es la de IBM salvo
  que se escriba otra (en MB, como la escribe IBM), y su sistema z/OS es
  el unico del servidor o uno que se elige (una stand-alone puede ser de
  varios).  Anadir volumenes vale al momento; crear, modificar o eliminar
  una libreria, en el siguiente arranque del servidor.
- `operador`: en una libreria stand-alone, devolver un volumen a scratch;
  volver atras, liberar y sustituir volumenes retenidos (abajo); comprobar
  una imagen.
- `admin-librerias` y `auditor` tambien pueden comprobar una imagen.

**Devolver a scratch** (stand-alone): si el volumen tiene datos (PRIVATE)
o no se sabe (UNKNOWN), hay que escribir su VOLSER para confirmarlo.
Antes, descatalogar en z/OS los data sets de esa cinta (por ejemplo
`DELETE dsn NOSCRATCH` de IDCAMS): el catalogo seguiria apuntando a una
cinta vacia.  La imagen va a la cuarentena de la libreria y se borra
pasados los dias de cuarentena del servidor, o se queda alli hasta que se
borre a mano si el servidor no tiene ese plazo.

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

Otras paginas: **Unidades** (cada unidad, su sesion y su volumen),
**Auditoria** (montajes y trabajos, con el rol de auditoria),
**Cambios** (el diario de administracion), **Configuracion** (la
configuracion guardada y lo pendiente de reinicio), **Nube** (solo en un
servidor que la usa: como van las copias de cada libreria, lo que esta en
curso y la cola; con `operador` o `admin-librerias`, parar las copias y
reanudarlas; y, en el menu de cada volumen, copiarlo, traerlo o quitarlo del disco:
`ETAPE_ADMIN_GUIDE.md`, 4.3.3), **Sistemas** (con varios z/OS) y
**Servidores** (otros servidores ETAPE registrados).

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
ponerles una contrasena nueva, desbloquearlos, revocar sus claves y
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

## 8. Si algo no cuadra

- La cabecera dice cuando llegaron los ultimos datos; sin respuesta de la
  API lo avisa y guarda lo ultimo que vio.
- Cada pagina muestra el error del servidor tal como llega.
- Si z/OS no conecta: el paso "z/OS conectado" de Puesta en marcha y la
  tabla de mensajes de `INSTALL.md`, 6.1.
- Para soporte, el paquete de diagnostico: `python tools/etape_diag.py`
  (`ETAPE_ADMIN_GUIDE.md`, 8.1).
