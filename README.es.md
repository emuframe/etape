# Emuframe Tape Server (ETAPE)

Libreria de cintas virtual para IBM z/OS 3.1 y 3.2.  ETAPE presenta a z/OS
unidades de cinta IBM 3480, 3490E y 3590, en librerias de SMS o
stand-alone, y guarda los cartuchos como ficheros en un servidor fuera del
mainframe, al que habla por TCP/IP.  Los trabajos no cambian: BSAM, QSAM,
EXCP, DFSMSdss, DFSMShsm y las utilidades de siempre escriben y leen como
con una libreria real, con DFSMSrmm y OAM.

> **Aviso importante.**  ETAPE es un **proyecto de laboratorio, de
> investigacion y aprendizaje**, hecho con herramientas de inteligencia
> artificial.  **No es un producto de nivel empresarial ni un producto
> comercial**: para entornos de produccion recomendamos acudir a las
> empresas especializadas que ofrecen productos similares, con soporte de
> profesionales.  Se entrega **TAL CUAL y sin soporte de ningun tipo**, y
> Emuframe **no se hace responsable** de ningun mal funcionamiento ni de
> sus consecuencias: quien lo usa lo hace por su cuenta y riesgo.  Solo se
> ha probado en laboratorio (IBM Z Development and Test Environment), con
> z/OS 3.1 y 3.2; segun el nivel de mantenimiento (RSU o PTF) puede
> comportarse distinto.  Cada version es valida hasta la fecha que figura
> en su release.  Las condiciones completas estan en [`LICENSE`](LICENSE)
> (traduccion en [`LICENCIA.md`](LICENCIA.md)).

English: [`README.md`](README.md).

## Que hace hoy

- Hasta **256 unidades** a la vez en hasta 8 rangos, cada uno una libreria
  (MTL de SMS, con RMM y OAM) o un grupo stand-alone (el servidor es el
  catalogo).  Probado con 256 unidades de cada tipo y mezcladas.
- **3480** (MEDIA1), **3490E** (MEDIA1 y MEDIA2) y **3590** (MEDIA3 y
  MEDIA4).
- **Montajes como una libreria real**: especificos y scratch (de los pools
  de RMM o del servidor), una peticion de montaje nunca se pierde, el
  REWIND UNLOAD siempre descarga.
- **Recuperacion sin IPL**: un trabajo pillado en una unidad se termina
  (CANCEL, `F ETAPESRV,FAIL,UNIT=`) y la unidad vuelve a servir; si la STC
  cae, la siguiente reclama la anterior.
- **Integridad**: cada sincronizacion de z/OS es un compromiso duradero en
  el servidor; una escritura cortada nunca se repite a ciegas: el volumen
  queda retenido y el operador decide.  Compresion opcional en z/OS
  (DFLTCC).
- **Donde se guardan las cintas**: un disco local o una carpeta de red (NAS)
  y, detras de cualquiera de los dos, si se quiere, una copia en una nube
  compatible con S3.
- **Auditoria**: por cada fichero abierto y cerrado, el trabajo, JOBID,
  paso, DSN y volumen, en un diario encadenado con SHA-256.
- **Administracion**: API y web (espanol e ingles) con usuarios, cinco
  roles y diario de cambios; la API valida cada operacion.
- **Supervision**: alertas en la web, por webhook o por syslog, y metricas para
  Prometheus.

## Piezas

```
 z/OS 3.1/3.2                                   servidor de cintas
 +-------------------------------+   TCP/IP    +--------------------------+
 | ETAPESRV (STC): las unidades, | <---------> | per_drive_server.py      |
 |   los montajes, el canal      |   ETP2,     |   imagenes VOLSER.aws,   |
 | IFG019VM: salida OCE          |   una       |   diarios, auditoria     |
 | ETAPUX20: salida de DFSMSrmm  |   sesion    |   API + web /ui/         |
 +-------------------------------+   por unidad +--------------------------+
```

## Beta publica (0.1.10)

ETAPE es una beta: no es para produccion.  El binario de z/OS solo se
activa, por defecto, en IBM Z Development and Test Environment o en un
entorno equivalente que z/OS identifique como tipo de maquina 1090; `EMULATOR=NO` en ETAPECFG lo desbloquea por cuenta y
riesgo de quien lo use, sin soporte en la beta.
Lo que todavia no hace y lo que no esta medido: [`ETAPE_BETA_LIMITS.md`](ETAPE_BETA_LIMITS.md).
ETAPE no es un producto de IBM; IBM no lo soporta ni lo respalda.

## Descarga

Cada version publicada es una release de GitHub con:

- `etape-zos-0.1.10.xmit`: la parte de z/OS, la biblioteca de carga en
  formato TSO TRANSMIT (los modulos `ETAPESRV`, `IFG019VM`, `ETAPUX20` y
  `ETAPSCRD`);
- el servidor de cintas y la web, que son tambien este repositorio;
- `SHA256SUMS` y una atestacion de procedencia por fichero.

Como comprobar la descarga y como instalar: [`INSTALL.md`](INSTALL.md).

## Documentacion

| Documento | Para que |
|---|---|
| [`INSTALL.md`](INSTALL.md) | Requisitos, descarga y verificacion, instalacion en z/OS y del servidor, el primer trabajo y que hacer si z/OS no conecta, actualizar los dos lados a la vez, y copia de seguridad y restauracion; en ingles, [`INSTALL.en.md`](INSTALL.en.md) |
| [`ETAPE_WEB_GUIDE.md`](ETAPE_WEB_GUIDE.md) | Primeros pasos con la web de administracion, con capturas; en ingles, [`ETAPE_WEB_GUIDE.en.md`](ETAPE_WEB_GUIDE.en.md) |
| [`ETAPE_ADMIN_GUIDE.md`](ETAPE_ADMIN_GUIDE.md) | Configuracion (ETAPECFG y servidor), ordenes, volumenes, web y roles, auditoria, recuperacion sin IPL; en ingles, [`ETAPE_ADMIN_GUIDE.en.md`](ETAPE_ADMIN_GUIDE.en.md) |
| [`ETAPE_ZOS_INTERFACES.md`](ETAPE_ZOS_INTERFACES.md) | Que usa ETAPE de z/OS (interfaces documentadas y las que no lo son), por que entra por STARTIO, sus salvaguardas y la declaracion de soporte; en ingles, [`ETAPE_ZOS_INTERFACES.en.md`](ETAPE_ZOS_INTERFACES.en.md) |
| [`ETAPE_BETA_LIMITS.md`](ETAPE_BETA_LIMITS.md) | Limites conocidos de la beta; en ingles, [`ETAPE_BETA_LIMITS.en.md`](ETAPE_BETA_LIMITS.en.md) |
| [`ETAPE_MESSAGES.md`](ETAPE_MESSAGES.md) | Catalogo de mensajes ETAPnnnx |
| [`CHANGELOG.md`](CHANGELOG.md) | Que cambio en cada version, publicada o no |
| [`SECURITY.md`](SECURITY.md) | Como comunicar un problema de seguridad y la cadena de suministro |
| [`LICENSE`](LICENSE) | La licencia de la beta (el texto que vale, en ingles); traduccion en [`LICENCIA.md`](LICENCIA.md) |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | En esta fase de beta no se aceptan contribuciones |
| [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) | Los componentes de terceros de la web y sus licencias |

## Repositorio

- [`python_server/`](python_server/): el servidor de cintas (solo la biblioteca estandar de
  Python 3.11 o posterior).
- [`web/dist/`](web/dist/): la web de administracion ya construida (React, TypeScript,
  Vite, IBM Carbon); la sirve el propio servidor.
- [`tools/`](tools/): las herramientas del operador (`etape_users.py`,
  `etape_standalone.py`, `etape_health.py`, la sonda de salud,
  `etape_diag.py`, el paquete de diagnostico, `etape_storage.py`, que prueba una
  carpeta antes de que guarde cintas, `etape_cloud.py`, las copias en la nube,
  `etape_drain.py`, que reinicia el servidor sin hacer fallar un trabajo,
  `etape_journals.py`, los meses antiguos de los diarios, y
  `etape_backup.py`, la copia de seguridad sin parar el servidor),
  el servidor MCP para un asistente de IA (`etape_mcp.py`) y el instalador
  (`etape_setup.py`, con `etape_zosgen.py`, que escribe la parte de z/OS).
- [`docs/etape-openapi.json`](docs/etape-openapi.json): la descripcion de la API
  (OpenAPI 3.1).
- [`docker/`](docker/): la imagen de contenedor del servidor (su `Dockerfile`).
- [`deploy/`](deploy/): el servidor como servicio (la unidad de systemd y la tarea
  programada de Windows), el ejemplo de respuestas del instalador y, en
  `deploy/monitoring/`, ejemplos para Prometheus y Grafana.
- La raiz: el procedimiento de la STC ([`ETAPESRV_PROC.jcl`](ETAPESRV_PROC.jcl)), la muestra de
  configuracion ([`ETAPECFG.cfg`](ETAPECFG.cfg)), los trabajos de scratch ([`EXPROC.jcl`](EXPROC.jcl),
  [`SCRDELTA.jcl`](SCRDELTA.jcl), [`SCRDALOC.jcl`](SCRDALOC.jcl), [`SCRFULL.jcl`](SCRFULL.jcl)) y la documentacion.

Las fuentes HLASM de la parte de z/OS no se publican.
