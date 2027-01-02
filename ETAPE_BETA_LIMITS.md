# Emuframe Tape Server (ETAPE): limites conocidos de la beta

Lo que ETAPE 0.1.10 no hace todavia, lo que no esta medido y lo que hay que
saber antes de ponerlo delante de trabajo real.  Cada punto dice que pasa,
que hacer y donde esta el detalle.  ETAPE no es un producto de IBM: IBM no
lo soporta ni lo respalda (`ETAPE_ZOS_INTERFACES.md`, 4).

English: `ETAPE_BETA_LIMITS.en.md`.

## 1. Alcance

- **z/OS 3.1 y 3.2, nada mas.**  En cualquier otro nivel, una mod level
  nueva incluida, el ACTIVATE se niega (`ETAP565E`) sin tocar nada de IOS.
  z/OS 2.5 no esta admitido.
- **Unidades 3480, 3490E y 3590.**  No hay 3592.
- **Hasta 256 unidades y 8 rangos por STC.**  Mas unidades, en otra LPAR
  con su propia STC contra el mismo servidor (`ETAPE_ADMIN_GUIDE.md`,
  4.2.1).
- **Solo en IBM Z Development and Test Environment o en un entorno
  equivalente, por defecto** (el que z/OS identifica como tipo de maquina
  1090): en cualquier otra maquina el ACTIVATE se niega
  (`ETAP716E`) sin tocar nada de IOS (`INSTALL.md`, 2.1).  `EMULATOR=NO`
  en ETAPECFG quita esa puerta **por cuenta y riesgo de quien lo haga**:
  en una maquina que no es de tipo 1090, ETAPE no tiene soporte en la
  beta; lo dice en cada ACTIVATE y en `STATUS` (`ETAP742W`).  Lo que no
  esta probado en una maquina real: `INSTALL.md`, 2.3.
- **Probado en IBM Z Development and Test Environment.**  No esta medido
  en un servidor IBM Z de produccion: ni la traza de GTF que demuestra que
  ninguna orden de ETAPE llega al canal, ni el coste por E/S para los demas
  dispositivos (unos 0,54 microsegundos en el sistema de pruebas).
- **El servidor de cintas en Windows** vigila como mucho 510 sesiones a la
  vez: con mas unidades lo avisa al arrancar y una unidad de mas espera a
  que acabe otra sesion.  Para mas, Linux (probado con 512 unidades).
- **Con `SERVERIP2`, un montaje que el servidor no acaba en unos 45 s falla**
  y el trabajo se repite: por ejemplo, la primera vez que monta una imagen de
  muchos GB copiada a la carpeta, que lee entera (guia de administracion, 3.2).
- **Las imagenes, en un disco local** (NTFS, ext4, xfs) **o en una carpeta de
  red.**  Con un servidor de ficheros de otra maquina estan probados SMB, con el
  servidor de cintas en Windows, en Linux y en un contenedor, y NFS 4.2, en Linux y
  en un contenedor.  NFS 3 y los equipos de otros fabricantes, no.  Ampliar una cinta de muchos GB
  (`DISP=MOD`) en una carpeta lenta puede tardar mas de lo que z/OS espera.
  En Linux, si la carpeta deja de contestar mientras se escribe una cinta, el
  servidor no acaba su parada hasta que contesta.  Por SMB, Linux pide un nucleo
  6.17 o posterior, o uno con el arreglo de septiembre de 2025: sin el se puede
  perder un fichero de estado del servidor.  Antes de usarla: guia de
  administracion, 4.3.2.
- **El nivel de nube (S3)** esta probado con el servidor de cintas en Windows, en
  Linux y en un contenedor, con dos almacenes de pruebas en la misma maquina y con el
  de un proveedor, con cintas de 200 MB.  Con otro proveedor, empezar por
  `etape_cloud.py probe` y por copias, sin `evict` (guia, 4.3.3).  Las clases de archivo no se admiten.
- **Las metricas y las alertas** estan probadas con receptores propios.  No con un
  Prometheus, un Grafana, un chat ni un recolector de logs de verdad.  Antes de
  confiar en ellas, comprobar los ejemplos con sus herramientas y enviar una prueba a
  cada destino (`ETAPE_ADMIN_GUIDE.md`, 8.2 y 8.3).
- **El servidor MCP** (`tools/etape_mcp.py`), para un asistente de IA, esta probado con
  los mensajes del protocolo y en nuestro laboratorio.  No se promete ningun cliente en
  particular: probar el que se vaya a usar, primero solo con lecturas
  (`ETAPE_ADMIN_GUIDE.md`, 7.8).
- **Contenedor:** la imagen se construye desde el repositorio
  (`docker/Dockerfile`, `INSTALL.md` 5.2); no hay imagen publicada ni
  despliegue para orquestadores.
- **Sin zIIP:** la compresion en z/OS (DFLTCC) corre en los procesadores
  generales.
- **DFSMShsm** probado en su ciclo basico (migracion a ML2, recall,
  copia de seguridad y recuperacion de un data set), no en una instalacion
  con su carga real.

## 2. Seguridad

- **ETP2 en claro mientras no se encienda TLS.**  La conexion entre
  ETAPESRV y el servidor lleva los datos de las cintas; por defecto, sin
  cifrado ni autenticacion, y la protege la red: un segmento solo para z/OS
  y el servidor, el cortafuegos y la lista de direcciones de cada sistema
  (`ETAPE_ADMIN_GUIDE.md`, 4.5.1).  TLS con AT-TLS de z/OS se enciende
  sistema a sistema (4.5.2); todavia no con alta disponibilidad.  Se ha probado con programas en el lugar de
  z/OS, aun no con el AT-TLS de un z/OS.
- **ETAPE no cifra las copias de la nube.**  Viajan por HTTPS, y en el bucket
  estan las imagenes de las cintas tal cual: activar el cifrado del propio
  almacen y limitar quien puede leer el bucket (`ETAPE_ADMIN_GUIDE.md`,
  4.3.3).
- **Una alerta que se envia sale de la maquina.**  Lleva el nombre del servidor,
  de la libreria y del sistema z/OS, y VOLSER y numeros de unidad; nunca un trabajo,
  un usuario ni un fichero.  El syslog por UDP o TCP va en claro.  Un webhook tiene un
  token o una firma, no un certificado de cliente (`ETAPE_ADMIN_GUIDE.md`, 8.3).
- **Lo que lee un asistente de IA sale de la instalacion.**  Por el servidor MCP, los
  nombres de trabajos, usuarios y data sets van al proveedor de su modelo.  Una persona
  confirma cada cambio, pero eso no protege de un cliente que contesta solo, ni de un
  asistente que puede leer el fichero de la clave (`ETAPE_ADMIN_GUIDE.md`, 7.8.4).
- **RACF sin documentar.**  Las autorizaciones que necesita el usuario de
  la STC (DFSMSrmm por EDGXCI, el VARY de sus unidades, la orden que la
  salida de RMM da por MGCRE) no se han medido con un usuario restringido
  (`INSTALL.md`, 2.1).
- **Integridad del sistema:** la proteccion de almacenamiento del canal
  esta probada (un programa sin autorizacion no lee ni escribe por una
  cinta de ETAPE lo que su clave no le deja).  Falta la declaracion escrita
  del resto: la validacion de lo que llega de la red, quien puede dar las
  ordenes del operador y la proteccion de las areas comunes de ETAPE
  (`ETAPE_ZOS_INTERFACES.md`, A.12).

## 3. ETAPE y z/OS

- **Etiquetas: SL, y BLP solo para leer.**  NL, AL y NSL no: z/OS
  rechaza el cartucho de ETAPE (siempre lleva VOL1) y lo vuelve a pedir
  unas diez veces por segundo; tras cinco montajes seguidos el servidor
  rechaza el siguiente (`ETAP593W ... REMOUNT LOOP`) y el trabajo acaba
  solo con 413-08, la unidad libre (con la guarda apagada, cancelarlo).
  Escribir con NL o BLP sobre la VOL1 deja el volumen retenido
  (`ETAPE_ADMIN_GUIDE.md` 6.1 y 6.5).
- **La guarda del bucle de montajes necesita la auditoria.**  Cuenta los
  montajes que z/OS leyo y no acepto (la STC lo dice en cada descarga),
  con cualquier tipo de etiqueta; un paso que solo asigna la cinta o un
  OPEN aceptado no cuentan.  Sin la auditoria (sin diario, o parada tras
  un envio que fallo) no rechaza nada y lo dice en su log y en la linea de
  arranque: un trabajo NL hay que cancelarlo.  El rechazo dura 30
  segundos y es solo para el trabajo del bucle.  **La guarda se apaga** con
  `"remount_loop": {"enabled": false}` en la configuracion del servidor
  (`ETAPE_ADMIN_GUIDE.md` 4.2 y 6.1).
- **El driver de z/OS (la STC) y el servidor de cintas, siempre al mismo
  nivel.**  Una actualizacion o una vuelta atras cambian los dos a la vez.
  Con una STC de otro nivel no hay camino de compatibilidad: una anterior
  no conecta (`CAPABILITY WORD REQUIRED`) o ve rechazados sus montajes
  (`INVALID MNTS`), y una que no dice lo que hizo z/OS con cada montaje se
  sirve sin la guarda del bucle de montajes (`without CAP_VERIFY` en el
  log del servidor; `ETAPE_ADMIN_GUIDE.md` 6.1).
- **El gancho de STARTIO no es una interfaz de programacion de IBM.**
  ETAPE lo sabe y lo comprueba en cada nivel (`ETAPE_ZOS_INTERFACES.md`,
  2 y 3).  Lo que no ve: un PTF que cambie el comportamiento de IOS sin
  cambiar el nivel, la direccion de la rutina ni un campo.  **Tras aplicar
  mantenimiento a z/OS**, la revalidacion de `ETAPE_ZOS_INTERFACES.md` 3.8
  antes de trabajo real; es tarea de la instalacion.
- **No convive con otro software que se ponga delante de STARTIO.**  Si
  llego antes, ETAPE no se activa (`ETAP713E`).  Si llega despues, el
  DEACTIVATE de ETAPE no restaura nada (`ETAP540W`) y su bloque sigue en el
  camino de la E/S hasta el IPL.  No se ha probado con otro producto.
- Mientras esta activo, ETAPE no comprueba que la palabra de STARTIO siga
  siendo suya; lo ve el DEACTIVATE.
- **8 KB de almacenamiento comun hasta el IPL** por cada bloque de paso:
  uno sirve 128 activaciones y se reutiliza mientras no cambien el build
  ni los rangos de unidades.  Con mas de 1 MB, `ETAP573W`: planificar un
  IPL (`INSTALL.md`, 2.1).
- **Unos 3,1 MB de ECSA fija hasta el IPL** con cada version de ETAPE que
  cambia su canal virtual, desde el primer ACTIVATE de esa version: los de
  la anterior se quedan, por si una E/S de entonces los usa, y sirven otra
  vez si se vuelve a ella.  Y **1 MB de ECSA paginable** cada vez que
  cambian los rangos de unidades.  Si se instalan
  varias versiones entre dos IPL, contarlo en el `CSA` de IEASYSxx.
- **Unos 290 KB de CSA y 128 MB del comun de 64 bits hasta el IPL** cada
  vez que una STC muere y el ACTIVATE siguiente no puede probar que su E/S
  ha acabado (`ETAP454W DEAD INSTANCE ABANDONED`): una E/S aun en curso
  podria usarlos.  ETAPE sigue sin el IPL; si se repite, planificar uno
  (`ETAPE_ADMIN_GUIDE.md`, 9.4).
- **Medidas pendientes de la entrada de E/S:** la entrada IOCSCP con filtro
  de unidad y las situaciones MIH, recuperacion de caminos, ERP y EOV
  (`ETAPE_ZOS_INTERFACES.md`, 2.6).
- **TCP/IP con un buffer de envio de 1 MB** (`TCPMAXSENDBUFRSIZE`); sin el,
  la escritura cae a unos 27 MB/s por unidad (`INSTALL.md`, 2.1).
- **Unidades stand-alone con TAPEVOL de RACF activa:** un fichero abierto
  por volumen especifico (`DISP=MOD`, o un fichero posterior con
  `VOL=REF`) que pasa a otro volumen acaba `937-40` si el primero no tiene
  perfil TAPEVOL (con RMM `IGNORE`, z/OS lo trata como protegido).  No es
  de ETAPE; los remedios, en `ETAPE_ADMIN_GUIDE.md` (unidades
  stand-alone).
- **3480 y proteccion contra escritura:** la 3480 no tiene proteccion
  logica.  Si z/OS tiene que proteger el volumen (RACF solo con READ, un
  OPENRULE de RMM, o un DFSORT con `SORTOUT DISP=MOD` en una stand-alone),
  pide `IEC135A U` al operador, como con la unidad real.  ETAPE monta
  siempre con la escritura permitida: volver a montar la cinta no lo
  arregla y el trabajo acaba `413-08`.  Remedio: una 3490E, que tiene la
  proteccion y no lo pide, o el de IBM, permiso READ sobre el perfil
  `IEC.TAPERING` de la clase FACILITY de RACF (sin probar con ETAPE).  La
  3590 de ETAPE tampoco anuncia esa proteccion (sin probar: contar con lo
  mismo que en la 3480).
- **Borrado por seguridad (DATA SECURITY ERASE, el de `EDGINERS ERASE` de
  RMM):** quita de la imagen de la cinta todo lo que hay desde la posicion
  hasta el final, y la orden acaba cuando ya esta en el disco del servidor.
  La etiqueta del volumen se queda.  **No escribe encima de los bloques del
  disco que quedan libres ni llega a las copias que ya existen:** la
  cuarentena, las de la nube y las copias de seguridad.  Que hacer con
  ellas, en `ETAPE_ADMIN_GUIDE.md` 6.3.

## 4. Operacion

- **Un CANCEL dentro del OPEN, el CLOSE o el EOV** (lo mas frecuente, un
  trabajo que espera su montaje): el trabajo acaba y la unidad se
  reutiliza, pero queda un resto pequeno (alrededor de 1,2 KB) en la SQA y
  la ESQA, que es del address space del iniciador (`ETAP628W ... R=1`).  Sin IPL: parar y arrancar el
  iniciador en un momento sin trabajos (`ETAPE_ADMIN_GUIDE.md`, 9.5).
- **Los mensajes de desmontaje se acumulan** en la AMRF con unidades
  stand-alone o de una MTL (`IEF234E`, `IEC502E`), como con unidades
  reales: borrarlos o no retenerlos con MPFLSTxx (`ETAPE_ADMIN_GUIDE.md`,
  10.1).
- **El MIH no ve una E/S que ETAPE retiene esperando al servidor**, a
  proposito.  Si el servidor no vuelve, `F ETAPESRV,FAIL,UNIT=dddd` la
  termina con error de E/S (`ETAPE_ADMIN_GUIDE.md`, 9.1).
- **Una escritura cortada no se repite.**  El volumen queda retenido y el
  operador decide: liberarlo, volver a su ultimo fichero confirmado o
  sustituirlo.  Si un trabajo reescribe una cinta desde el principio, sus
  ficheros de antes casi nunca vuelven: el OPEN ya confirma las etiquetas
  nuevas, como en una cinta real (`ETAPE_ADMIN_GUIDE.md`, 6.5).
- **Un fichero nuevo en una cinta muy grande, como su primer uso tras reiniciar el
  servidor.**  La primera vez que una cinta se monta tras un arranque, el servidor
  la lee entera, y el OPEN de un fichero nuevo espera a esa lectura, escriba lo que
  escriba el trabajo.  Con una cinta de decenas de GB, si la lectura pasa de unos 7
  minutos, z/OS no espera: el trabajo falla y el volumen queda retenido (`DIRTY`),
  para volver a su ultimo fichero bueno (`ETAPE_ADMIN_GUIDE.md`, 6.5).  `DISP=MOD`
  no espera a esa lectura: su limite es el de la copia (misma guia, 4.3.2).
- **La hora UTC de z/OS y la del servidor tienen que ser la misma**, con
  dos minutos de margen, si hay librerias de RMM.  Un z/OS con el reloj TOD
  en hora local pide un cambio en `SCRDELTA` y `SCRFULL`
  (`ETAPE_ADMIN_GUIDE.md`, 6.3).
- **Nunca un VARY ONLINE a mano** de una unidad de ETAPE con la STC
  activa: queda preparada sin cinta y su montaje falla.  Las unidades las
  pone en linea el ACTIVATE (`ETAPE_ADMIN_GUIDE.md`, 9.6).
- **Si la carpeta de red de una libreria falta al arrancar el servidor**, las demas se
  sirven y los montajes de sus cintas esperan.  Pero no se sirve ninguna si falta la de
  la primera libreria (ponerla en un disco local) ni, con alta disponibilidad, si falta
  cualquiera.  Un trabajo que pide una cinta scratch de la que falta no espera: acaba con
  error.  Una carpeta que se monta en la maquina despues de arrancar el servidor no se ve
  dentro de un contenedor, y con systemd no esta probado todavia: si no la ve, reiniciar
  el servidor (`ETAPE_ADMIN_GUIDE.md`, 4.3.2).
- **Un servidor muerto no avisa.**  Sus alertas se acaban con el: alguien tiene que
  mirar desde fuera, o echar de menos su latido, que se pide con `heartbeat_minutes`
  (`ETAPE_ADMIN_GUIDE.md`, 8.3).
- **Con alta disponibilidad, los certificados del nodo que espera no estan en las
  alertas**, que son del que sirve: los dice su log y su `GET /api/v1/ha`
  (`ETAPE_ADMIN_GUIDE.md`, 4.4).
- **Un z/OS con el reloj atrasado solo se ve cuando se conecta.**  Lo que manda despues
  puede llegar tarde, y no se distingue de un reloj atrasado (`ETAPE_ADMIN_GUIDE.md`,
  8.3).
- **Las alertas van a un webhook o a un syslog**, sin proxy de salida.  No hay correo
  ni SNMP: los puede hacer un programa que reciba el webhook.  Por UDP y TCP nadie sabe
  si llegaron.
- **Alta disponibilidad del servidor:** la toma del relevo con dos nodos
  necesita un `fence_command` que escribe la instalacion para su entorno
  (`ETAPE_ADMIN_GUIDE.md`, 4.4).  Las librerias de un almacen con `ha` no van nunca en un
  servidor sin el, que no siempre ve al nodo que las sirve: los dos escribirian las
  mismas cintas (4.3.2).
- **Tamanos:** bloques de hasta 65.535 bytes en 3480 y 3490E y 262.144 en
  3590; un cartucho de hasta 4 TB (`ETAPE_ADMIN_GUIDE.md`, 4.2 y 6.6).
- **Programas de canal largos:** hasta 256 CCW en una cadena de datos,
  hasta 31 saltos dentro de ella (cada TIC cuenta uno, y cada 16 CCW
  seguidas otro mas), y unas 950 CCW distintas en todo el programa.  Mas
  alla, el programa acaba con error de E/S (un program check, o un error
  permanente de la unidad: ERA 47 en una 3480, 2C en una 3490E), nunca con
  datos equivocados.  Afecta a los programas que construyen
  programas de canal propios muy largos (EXCP); el mas largo visto en las
  pruebas tiene 16 CCW.  BSAM con `NCP=255` y `MULTACC` no esta probado.

## 5. Version

La primera beta publica es la 0.1.0.  Hasta la 1.0.0, la configuracion, el
protocolo ETP2 y la API pueden cambiar entre versiones; cada cambio que
afecte a una instalacion se dira con la version que lo trae
(`ETAPE_ADMIN_GUIDE.md`, 11).
