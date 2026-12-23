# Licencia de la beta de Emuframe Tape Server (ETAPE)

Versión 0.1.1, 23 de diciembre de 2026

Copyright (c) 2026 Emuframe. Todos los derechos reservados.

> **Traducción de cortesía.**  El texto vinculante es el inglés, en el fichero `LICENSE`.  Si los dos difieren, manda el inglés.

Esta no es una licencia de código abierto.  Permite usar el Software gratis.  No permite venderlo, compartirlo en un sitio distinto de su repositorio oficial, modificarlo ni construir sobre él.

> **AVISO IMPORTANTE: LÉALO ANTES DE INSTALAR O USAR EL SOFTWARE**
>
> - El Software es un **proyecto de laboratorio, de investigación y aprendizaje**.  **En ningún caso es un producto de nivel empresarial («enterprise grade») ni un producto comercial.**  Ya hay empresas especializadas que ofrecen productos similares, con soporte de profesionales; para entornos de producción, el Titular recomienda ponerse en contacto con ellas.
> - El Software se entrega **TAL CUAL**, con todos sus defectos.
> - **Cada versión es válida hasta la fecha que figura donde se publica**: un año desde su publicación, salvo que el Titular la amplíe (apartado 10).
> - **No se da ningún tipo de soporte**: ni ayuda, ni mantenimiento, ni correcciones, ni actualizaciones.
> - **El Titular no se hace responsable de ningún mal funcionamiento del Software ni de ninguna consecuencia de instalarlo o usarlo, y no pagará ninguna compensación por ellos.**  Usted lo usa por su cuenta y riesgo y bajo su propia responsabilidad.
> - El Software solo se ha probado en entornos de laboratorio, con **z/OS 3.1 y z/OS 3.2**.  Según el nivel de mantenimiento instalado (RSU o PTF sueltos), **su comportamiento puede ser diferente**.  Nunca se ha probado en un sistema de producción ni en hardware IBM Z, y no se recomienda usarlo en ellos.
> - Por defecto, la parte de z/OS **solo se activa en IBM Z Development and Test Environment o en un entorno equivalente que z/OS identifique como tipo de máquina 1090**; en cualquier otra máquina se niega a activarse (mensaje ETAP716E).  El parámetro `EMULATOR=NO` quita esa comprobación, sin soporte y por completo por su cuenta y riesgo.
> - Instálelo solo en un sistema de pruebas aislado que no comparta recursos con sistemas de producción, tenga una vuelta atrás antes de instalarlo y no guarde nunca en él la única copia de ningún dato.
> - En esta fase de beta, la parte de z/OS se ejecuta autorizada y con privilegios de sistema, y el tráfico entre z/OS y el servidor de cintas no va cifrado ni autenticado.  La seguridad de la instalación es responsabilidad de quien lo instala.
> - El Software no es un producto de IBM y puede afectar al soporte que IBM dé a un sistema donde esté instalado.
>
> Las condiciones que siguen lo desarrollan por completo; si difieren de este aviso, mandan las condiciones.
>
> Al instalar o usar el Software usted acepta esta licencia.  Si no la acepta, no instale ni use el Software.

## 1. Definiciones

- **«Titular»**: el propietario del Software, que lo publica con el nombre «Emuframe».
- **«Software»**: la beta de Emuframe Tape Server (ETAPE) que el Titular publica con esta licencia, en todas las formas en que se publica: la biblioteca de carga de z/OS en formato TSO TRANSMIT (XMIT), el programa servidor de cintas, la interfaz web, la documentación, los trabajos y la configuración de ejemplo, y cualquier actualización que el Titular publique con esta licencia.  El Software es la obra propia de ETAPE: su driver de z/OS, su servidor de cintas y su interfaz web.  No incluye los componentes de terceros del apartado 6.

  El Software se ha desarrollado con herramientas de inteligencia artificial, bajo la dirección del Titular.  El Titular dirigió el proyecto y reunió la documentación oficial de IBM que sirvió de referencia: la que IBM publica en internet, abierta a todo el mundo.  El código del Software, su documentación y sus pruebas los generaron esas herramientas.  Esa documentación de IBM solo se usó como referencia y no forma parte del Software.  Proteja o no el derecho de autor cada parte del Software, estas condiciones son las condiciones con las que el Titular pone el Software a disposición.
- **«Usted»**: la persona o la organización que instala o usa el Software.  Si lo instala o lo usa para una organización, «usted» es esa organización, y acepta esta licencia en su nombre.
- **«Uso interno»**: ejecutar el Software en sistemas que usted posee o controla, para tratar sus propios datos en sus propias operaciones.

## 2. Lo que puede hacer

Con todas las condiciones de esta licencia, el Titular le concede una licencia gratuita, no exclusiva, intransferible, sin derecho a sublicenciar y revocable para:

1. instalar y ejecutar el Software para su uso interno, teniendo en cuenta lo que dice el apartado 7 sobre dónde se ha probado;
2. hacer las copias del Software que necesite para ello, también copias de seguridad;
3. cambiar los ficheros de configuración, los parámetros y los trabajos de ejemplo que acompañan al Software, solo en lo necesario para instalarlo y ejecutarlo.

No se concede ningún otro derecho.  Todo lo que esta licencia no permite expresamente queda reservado al Titular.

## 3. Lo que no puede hacer

Ni usted ni nadie con su permiso puede:

1. vender, alquilar, arrendar o prestar el Software, ni cobrar por él de ninguna forma;
2. incluir el Software, o una parte, en un producto, un servicio o cualquier otra oferta, de pago o gratuita;
3. dar el Software, o lo que hace, a otros como servicio alojado, gestionado, externalizado o de cualquier otro tipo, de pago o gratuito;
4. distribuir, publicar o compartir el Software, o una parte, por cualquier medio que no sea el lugar oficial donde lo publica el Titular (hoy, el repositorio público del Software); quien quiera el Software debe descargarlo de allí.  Sí puede indicar a otros cuál es ese lugar oficial.  Las condiciones de servicio de GitHub permiten a sus usuarios ver y copiar (fork) los repositorios públicos dentro de GitHub; eso no da a nadie ningún derecho sobre el Software más allá de esta licencia;
5. modificar, adaptar o traducir el Software, ni crear obras derivadas de él, salvo lo que permite el apartado 2.3;
6. usar el Software, o una parte, incluido su código fuente, para crear otro producto o servicio;
7. desensamblar, descompilar o aplicar ingeniería inversa al Software, salvo en la medida en que la ley aplicable lo permita expresamente pese a esta limitación;
8. quitar o cambiar cualquier aviso de copyright, esta licencia o cualquier otro aviso de propiedad del Software;
9. obtener dinero o cualquier otro ingreso del Software de ninguna forma.

Que partes del Software se puedan leer como código fuente no le da ningún derecho aparte de los del apartado 2.

## 4. Contribuciones

El Titular no acepta contribuciones al Software: ni código, ni parches, ni pull requests, ni incidencias, ni documentos.  Lo que se envíe se puede cerrar o borrar sin revisarlo.

## 5. Propiedad y nombres

El Software se licencia, no se vende.  El Titular conserva todos los derechos, la titularidad y el interés sobre el Software.

Esta licencia no da derecho a usar los nombres «Emuframe» o «ETAPE», ni ningún logotipo del Titular, salvo para referirse al Software con verdad.

IBM, z/OS y otros nombres de productos de IBM son marcas de International Business Machines Corporation.  El Software no es un producto de IBM, e IBM no lo respalda.

## 6. Componentes de terceros

La interfaz web incluye componentes de terceros (bibliotecas y fuentes de código abierto) que conservan sus licencias de origen.  A esos componentes se les aplican esas licencias, no esta, y el Titular las respeta: los componentes y sus licencias se enumeran en el fichero THIRD_PARTY_NOTICES.md, y los textos de esas licencias, con los avisos de copyright de cada componente, están en el fichero web/dist/third-party-licenses.txt; los dos acompañan al Software.  Nada de esta licencia limita los derechos que esas licencias le dan sobre esos componentes.

## 7. Software beta

El Software es el resultado de un proyecto de laboratorio, de investigación y aprendizaje: un experimento sobre hasta dónde las herramientas de inteligencia artificial permiten construir software de sistema de este tipo.  Es una versión de laboratorio gratuita.  En ningún caso es un producto de nivel empresarial ni un producto comercial, ni se ofrece como tal.  Ya hay empresas especializadas que ofrecen productos similares, con soporte de profesionales; para entornos de producción, el Titular recomienda ponerse en contacto con ellas.  Es una beta: no está terminado, puede tener errores y puede cambiar o dejar de funcionar.  Como su código lo generaron herramientas de inteligencia artificial, puede tener errores que sus pruebas no han detectado.  Se entrega sin soporte: el Titular no está obligado a dar soporte, mantenimiento, correcciones ni actualizaciones.  Cada usuario es responsable de probar el Software en sus propios sistemas antes de confiar en él.

El Software solo se ha probado en entornos de laboratorio (IBM Z Development and Test Environment), con z/OS 3.1 y z/OS 3.2.  Su comportamiento puede ser diferente con otros niveles de mantenimiento de esas versiones (RSU o PTF sueltos) y con cualquier otra versión.  No se ha probado en ningún sistema de producción ni en hardware IBM Z (un mainframe físico).  Se desconoce cómo se comporta en un mainframe real, por lo que no se recomienda usarlo en ese tipo de sistemas, aunque pueda ser compatible con ellos.

Por eso, por defecto la parte de z/OS del Software solo se activa en IBM Z Development and Test Environment o en un entorno equivalente que z/OS identifique como tipo de máquina 1090: en cualquier otra máquina se niega a activarse, con el mensaje ETAP716E, y no cambia nada del sistema.  El parámetro `EMULATOR=NO` quita esa comprobación.  Usarlo no tiene soporte en la beta y es por completo por su cuenta y riesgo y bajo su propia responsabilidad (apartado 9).

El Titular recomienda estas precauciones, y solo usted decide si las sigue:

- instalar el Software solo en un sistema de pruebas aislado que no comparta recursos con sistemas de producción: ni sysplex, ni DASD, ni catálogos, ni datos de gestión de cintas en común con ellos;
- antes de instalarlo, tener una vuelta atrás: copias de las bibliotecas del sistema y de los miembros de parmlib que la instalación cambia;
- no guardar nunca en el Software la única copia de ningún dato: las cintas virtuales son ficheros del servidor de cintas, y se pueden dañar o perder;
- en esta fase de beta, la parte de z/OS se ejecuta autorizada y con privilegios de sistema, y el tráfico entre z/OS y el servidor de cintas no va cifrado ni autenticado; la seguridad de la instalación (RACF, red, cortafuegos y acceso a la interfaz web) es responsabilidad de quien lo instala;
- el Software no es un producto de IBM y puede afectar al soporte que IBM dé a un sistema donde esté instalado: si abre un problema con IBM, diga que el Software está instalado, o reproduzca el problema sin él.  Usted necesita sus propias licencias de los productos de IBM que use con el Software.

El Titular puede publicar versiones posteriores con otras condiciones, también de pago.  Esta licencia solo se aplica a las versiones publicadas con ella.

## 8. Sin garantía

En la máxima medida que permita la ley aplicable, el Software se entrega «tal cual» y con todos sus defectos, sin garantía de ningún tipo, expresa o implícita, incluidas las de comerciabilidad, idoneidad para un fin concreto, exactitud o no infracción.

La parte de z/OS del Software se ejecuta con autoridad de sistema.  Solo usted decide dónde instalar y ejecutar el Software, y es responsable de probarlo antes de cualquier uso en producción y de guardar copias de seguridad de sus datos.

## 9. Su responsabilidad; sin responsabilidad ni compensación del Titular

Usted usa el Software por su cuenta y riesgo y bajo su propia responsabilidad.  Solo usted responde de la decisión de instalarlo y usarlo, de cómo lo usa y de todas las consecuencias de ese uso.

En la máxima medida que permita la ley aplicable, el Titular no responde de ningún mal funcionamiento del Software, ni de ningún daño o pérdida derivados del Software o de esta licencia, sea cual sea su causa o fundamento jurídico, incluidos la pérdida o corrupción de datos, la interrupción de sistemas o servicios, el lucro cesante y los daños indirectos o consecuenciales, y no pagará ninguna compensación, indemnización, reembolso ni daños por ninguna consecuencia de instalar, usar o no poder usar el Software.

Usted mantendrá indemne al Titular frente a cualquier reclamación de un tercero que nazca de su uso del Software o de su incumplimiento de esta licencia.

Este apartado no limita la responsabilidad que la ley aplicable no permite limitar, como la derivada de dolo.

## 10. Validez y fin de la licencia

Cada versión del Software es válida durante un año desde la fecha en que el Titular la publica.  Donde publica cada versión, el Titular indica su fecha de publicación y la fecha hasta la que es válida.  El Titular puede ampliar ese plazo, al publicar la versión o después, indicando la nueva fecha en el mismo lugar.  Cuando ese plazo acaba, esta licencia termina para esa versión.

Esta licencia también termina sola, sin aviso, si usted incumple cualquiera de sus condiciones.

El Titular también puede terminarla, para usted o para todos, publicando un aviso donde se publica el Software.

Cuando la licencia termina porque acaba su plazo o por un aviso del Titular, usted tiene 30 días para dejar de usar el Software; durante esos 30 días solo puede usarlo para sacar sus datos de él.

Cuando la licencia termina, debe dejar de usar el Software y borrar todas las copias que tenga.  Sus datos siguen siendo suyos.  Los apartados 3 a 12 siguen vigentes tras el fin de la licencia.

## 11. Ley e idioma

Esta licencia se rige por la ley española, y son competentes los tribunales de España, sin perjuicio de las normas imperativas que protegen a los consumidores.

El texto inglés es el vinculante.  Cualquier traducción es solo de cortesía.

## 12. Disposiciones generales

Usted es responsable de cumplir todas las leyes que se apliquen a su uso del Software, incluidas las de control de exportaciones y las que protegen los datos personales que trate con él.

Si alguna parte de esta licencia es nula o no se puede hacer cumplir, el resto sigue aplicándose, y esa parte se aplica en la medida en que la ley lo permita.

Que el Titular no exija una condición de esta licencia no supone que renuncie a ella.

El Titular puede ceder a otro sus derechos y obligaciones de esta licencia.  Usted no puede ceder los suyos.
