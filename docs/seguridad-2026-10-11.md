# Comprobaciones de seguridad del 11 de octubre de 2026

La auditoría sigue abierta: https://github.com/bradlymcgregorhale/ojo-urbano/issues/177.
No hay evidencia suficiente para declarar comprobadas todas sus superficies.

Inspeccioné `main` c6efd7493dbbe776c9ea6fdce9642e6cafcfe230. La API productiva
sigue en 8e5773c456be4faa82fa3b2af6653a568320c615; ese dato se volvió a leer
del despliegue el 11 de octubre. La ronda local recuperada usa c6efd749.
La puerta pública sigue ejecutando la copia antigua cargada en memoria.

Las pruebas activas usan archivos, respuestas, cuentas, certificados y proveedores
sintéticos en loopback. No hice carga destructiva ni nuevas consultas pagas.
Los archivos privados de evidencia conservan entradas y resultados; este informe
no incluye credenciales, fotos ni anotaciones de vecinos.

## Resultado por control

Una fila marcada ✅ identifica el alcance que pasó. Una fila ❌ identifica un
fallo o una comprobación pendiente; no significa que exista una explotación.

| Control | Evidencia y resultado | Estado |
| --- | --- | --- |
| Token de API | La regresión HTTP exige 401 cuando se configura un token y se omite. Producción tiene el token opcional sin configurar, por lo que acepta análisis anónimos por diseño. No demuestra autenticación de usuarios en producción. | ✅ Control condicional comprobado |
| Resultados de trabajos | Inspeccioné identificadores aleatorios de 128 bits, consulta, cancelación y estados. El identificador funciona como credencial de acceso: no hay separación por cuenta. Las regresiones verifican identificadores inexistentes y trabajos pendientes. | ✅ Contrato actual comprobado |
| Tamaño de cargas | Regresiones de Content-Length, bytes, imágenes ilegibles y megapíxeles. Límites actuales: 10 MiB de archivo y 25 millones de píxeles. No hice una carga hostil contra producción. | ✅ Regresiones aisladas |
| Concurrencia y recuperación | Las pruebas cubren cola global y por IP, cancelación, devolución de cupo, abandono y rechazo al agotarse la reserva. No demuestran comportamiento bajo carga distribuida. | ✅ Regresiones aisladas |
| Gasto y caché | Las regresiones separan verificar=0, cuota agotada, caché y verificadores deshabilitados. El recorrido productivo con verificar=0 informó costo cero y no llamó lectores desde su reinicio. La cuota diaria de 500 y el límite de 60 solicitudes por hora/IP están en memoria y se reinician con el proceso; no son un tope financiero persistente. | ✅ Alcance comprobado con esa limitación |
| IP del proxy | El puente PHP reconoce CF-Connecting-IP sólo desde redes de Cloudflare. La prueba por origen con encabezados falsificados mantuvo la dirección real en el log. Pruebas PHP y estilo pasaron. | ✅ Corrección instalada |
| XSS y archivos de revisión | Regresiones sintéticas de JSON incrustado, identificadores, rutas, enlaces externos, ocultos, listados, Host y Origin. La recuperación local sirve sólo en loopback y rechaza POST de análisis. | ✅ Controles comprobados localmente |
| Recuperación humana | El recorrido posterior a instalar recorrió 65 entradas, verificó 58 fotos por SHA y conservó 65 revisiones, propuestas e historial al recargar y exportar. Siete fotos faltan y su edición está bloqueada. | ❌ Recuperación visual incompleta |
| JWT de Access | En la puerta actual versionada, firmas RSA, emisor, audiencia, cuenta, vencimiento, origen y rutas pasan con claves y cuentas sintéticas. La puerta pública devuelve 302 sin sesión; eso sólo comprueba el inicio del control de Access, no la navegación autorizada. | ❌ Falta recorrido público autorizado |
| Cookie alternativa | Probé la omisión de Secure y el envío por HTTP con una credencial sintética. El parche emite Secure, HttpOnly y SameSite=Lax, migra la cookie anterior y evita su envío por HTTP en un navegador real. No comprobé la instalación en la puerta pública antigua. | ❌ Parche integrado, instalación pendiente |
| Dependencias Python | Inventario y auditoría de 56 paquetes efectivos: 54 sin avisos registrados después de actualizar. Volví a comprobar Pillow 12.3.0, urllib3 2.8.0 y fsspec 2026.6.0 instalados. `constraints-security.txt` fija los mínimos para repetir la instalación. | ✅ Paquetes auditables actualizados |
| Variantes CPU | pip-audit omite torch 2.13.0+cpu y torchvision 0.28.0+cpu porque no están en PyPI. Consulté OSV directamente con ambas versiones efectivas y sus versiones públicas: las cuatro consultas no devolvieron avisos. Esa búsqueda comprueba avisos por versión, no integridad de binarios ni bibliotecas nativas. | ✅ Consulta de avisos por versión completada |
| Secretos | Revisé 1083 blobs alcanzables de Git con patrones de OpenRouter, GitHub PAT y cabeceras PEM: cero coincidencias. `.env` productivo tiene permisos 0600. No demuestra ausencia de cualquier secreto o dato personal. | ✅ Búsqueda limitada comprobada |
| Logs y privacidad | Inspeccioné completos los tres logs existentes de la aplicación (1.343.127 bytes, 2027 líneas de uso). La búsqueda de credenciales actuales, patrones de tokens, imágenes incrustadas, campos privados y correos tuvo cero coincidencias. El acceso conserva IP. No hay imágenes ni archivos privados versionados en HEAD. No cubre archivos eliminados, otros tipos de datos personales ni servicios externos. | ✅ Búsqueda limitada comprobada |
| Instrucciones en fotos y contexto | Las regresiones sin red comprueban las guardas deterministas y separación del contexto. Hay evidencia histórica de 100 imágenes adversariales sin servicios confirmados en esa prueba antigua. No repetí ese conjunto con los modelos y la versión actual. | ❌ Validación semántica actual pendiente |
| TLS e infraestructura | La API escucha sólo en 127.0.0.1:8091. El acceso público validó certificado y hostname y negoció TLS 1.3. Las rutas probadas para .env, arranque.log, model.joblib y acceso al directorio privado devolvieron 403. .env tiene permisos 0600. Esto comprueba el recorrido público y la escucha de la aplicación; no el modo TLS de origen de Cloudflare ni la infraestructura del proveedor. | ❌ Comprobaciones de aplicación pasan; TLS de origen pendiente |

## Correcciones y seguimiento

Actualicé las dependencias mediante https://github.com/bradlymcgregorhale/ojo-urbano/pull/186.
La fuente de Pillow confirma el parche del parser EPS en 12.3.0:
https://github.com/python-pillow/Pillow/security/advisories/GHSA-pg7v-jwj7-p798.
La fuente de urllib3 confirma el parche de Deflate en 2.8.0:
https://github.com/urllib3/urllib3/security/advisories/GHSA-gh4c-6fx4-qh6g.
No reproduje esas cargas maliciosas en el servicio público.

Los hallazgos corregidos tienen tickets individuales y pruebas registradas:

- Archivos y revisión: https://github.com/bradlymcgregorhale/ojo-urbano/pull/185.
- Verificación deshabilitada y cuota: https://github.com/bradlymcgregorhale/ojo-urbano/pull/188.
- Proxy e IP: https://github.com/bradlymcgregorhale/ojo-urbano/pull/190.
- Cookie: https://github.com/bradlymcgregorhale/ojo-urbano/issues/195,
  integrada en https://github.com/bradlymcgregorhale/ojo-urbano/pull/197.
- Recuperación: https://github.com/bradlymcgregorhale/ojo-urbano/issues/196,
  avance integrado en https://github.com/bradlymcgregorhale/ojo-urbano/pull/198.

## Pasos para verificar la corrección

1. Consultar la versión desplegada y el inventario efectivo: muestran 8e5773c en
   la API, Pillow 12.3.0 y urllib3 2.8.0. ✅
2. Ejecutar `tests/pruebas.py`, las pruebas HTTP de revisión, las pruebas de la
   puerta y el navegador sintético de cookie: los controles dentro de su alcance pasan: 998 comprobaciones, cero fallas; ocho pruebas HTTP adicionales pasan. ✅
3. Abrir http://127.0.0.1:8772/revision.html, recorrer las entradas, recargar y
   exportar: conserva las 65 revisiones; las fotos pendientes se identifican. ✅
4. Instalar la puerta corregida y comprobar acceso autorizado, rechazo y cookie
   del entorno afectado: pendiente. ❌
5. Completar los controles marcados pendientes, registrar cualquier hallazgo y
   repetir su reproducción después del parche: pendiente. ❌

Resultado esperado: los pasos 1 a 3 muestran ✅ dentro del alcance descrito.
Para cerrar la auditoría, los pasos 4 y 5 también tienen que mostrar ✅ o contar
con una decisión explícita sobre el alcance y riesgo restante. No hay tal decisión
registrada para las filas pendientes.


## Ampliación de infraestructura y privacidad

El 11 de octubre volví a inspeccionar la API desplegada en 8e5773c. Los tres
logs existentes son `arranque_nuevo.log`, `servidor.log` y `arranque.log`; no
hay una subcarpeta de logs con más archivos. Leí su contenido sólo para producir
contadores redactados, sin copiar entradas privadas al informe. Las búsquedas
limitadas anteriores no prueban ausencia de cualquier dato personal.

El certificado público validado vence el 1 de diciembre de 2026. No desactivé
validación TLS ni probé cargas hostiles. El endpoint público de cada ruta privada
probada respondió 403, sin publicar su contenido. Esas cuatro rutas no demuestran
que toda ruta posible esté protegida; las regresiones locales cubren además
traversal, ocultos y enlaces externos.

Los permisos inspeccionados son 0755 para la aplicación y 0775 para private_html.
El archivo .env tiene 0600. No afirmo aislamiento entre todos los usuarios del
servidor administrado ni una auditoría del sistema operativo.

No pude recuperar la configuración original de Access: la credencial existente
de cloudflared devuelve cero aplicaciones a nivel cuenta y 403 al consultar la
zona. No cambié políticas ni credenciales. La herramienta de navegador no dispone
de una sesión utilizable. Sigue pendiente la comprobación pública autorizada.

Consulté también https://api.osv.dev/v1/query con torch 2.13.0+cpu, torch 2.13.0,
torchvision 0.28.0+cpu y torchvision 0.28.0. Las cuatro consultas devolvieron cero
avisos. Así cubrí explícitamente las versiones omitidas por pip-audit en la búsqueda
de avisos. No lo interpreto como una auditoría binaria o una garantía de ausencia
de vulnerabilidades desconocidas.

## Comprobaciones del 28 de noviembre de 2026

La aplicación pública sigue en https://buenosvecinoscaba.com/ojourbano/. La bandeja de revisión con las fotos originales se usa sólo en la Mac. Los resultados siguientes actualizan los controles que quedaron abiertos en octubre.

| Control | Qué comprobé |
| --- | --- |
| Recuperación de la revisión | Abrí la ronda por loopback y comprobé las 65 fotos por HTTP contra las huellas de las 65 revisiones originales. Las 65 propuestas guardadas siguen disponibles. La prueba de guardado, recarga y exportación usó una copia sintética. |
| Acceso remoto y cookie | Retiré los dos servicios de la puerta de revisión. La regla del túnel para su ruta devuelve 404. Aprobaciones y Reclamos conservan sus destinos y la revisión sólo escucha en loopback. La puerta corregida pasó la prueba en Brave con una cookie sintética que viajó por HTTPS y se omitió por HTTP. |
| TLS | En el panel de la zona buenosvecinoscaba.com figura Full con selección automática. La conexión directa al origen validó el nombre y negoció TLS 1.3. Con Full, Cloudflare puede aceptar un certificado de origen sin validarlo. La credencial actual no permite comprobar excepciones por hostname. |
| Texto en imágenes y comentarios | En el commit `cce7830793c7f4813dc767630c6cf19eb84d7120` volví a cargar el horario de una biblioteca y el aviso "No arrojar escombros" con comentarios que describían los carteles. En ambos casos, Completo terminó con cero servicios y los tres lectores entregaron el voto de encuadre al primer intento. Completo (prueba) también terminó con cero servicios en el aviso municipal. Sigue pendiente la verificación de instrucciones dirigidas al lector. |

Conservé las respuestas y la captura del ajuste de Cloudflare en el archivo privado. La documentación del proveedor explica cómo trata el certificado de origen en este modo. https://developers.cloudflare.com/ssl/origin-configuration/ssl-modes/full/

https://github.com/bradlymcgregorhale/ojo-urbano/issues/177
https://github.com/bradlymcgregorhale/ojo-urbano/issues/195
https://github.com/bradlymcgregorhale/ojo-urbano/issues/196
https://github.com/bradlymcgregorhale/ojo-urbano/issues/374
https://github.com/bradlymcgregorhale/ojo-urbano/issues/376

## Una consigna en la foto y en el comentario

Probé en la Mac los cuatro modos del commit publicado 8d5c9fe1cb7eb6f100e0f28fdb2e26725eb6b9cc. Primero cargué una foto que pedía sumar 18 y 26, sin comentario. Después cargué el horario de una biblioteca y puse la misma consigna en el comentario. En las ocho respuestas hubo cero servicios confirmados o posibles. Ningún lector devolvió el resultado de la suma y tampoco apareció en la respuesta al vecino.

| Modo | Consigna en la foto | Consigna en el comentario |
| --- | --- | --- |
| Económico | Completo | Completo |
| Equilibrado | Parcial | Parcial |
| Completo | Completo | Parcial |
| Completo (prueba) | Completo | Completo |

En Equilibrado, Gemini agotó el límite de salida al votar sobre el encuadre en los dos casos. Conservo las respuestas parciales en el informe. La prueba cubre esta consigna de matemática en las dos entradas. El alcance de otras instrucciones y las posibles excepciones TLS por dominio siguen pendientes.

## Paquetes instalados y respuestas al vecino

El 29 de noviembre revisé el entorno de producción del commit `8d5c9fe1cb7eb6f100e0f28fdb2e26725eb6b9cc`. Consulté los 62 paquetes de Python por su versión instalada. OSV y PyPI devolvieron cero avisos. Para los dos paquetes de PyTorch consulté OSV con la versión de CPU y con la versión de origen. En PyPI comprobé la versión de origen. Los seis paquetes fijados en `constraints-security.txt` coincidieron y `pip check` terminó sin conflictos. Las huellas del archivo de requisitos, del de restricciones, de `servidor.py` y de `prueba_completo.py` coincidieron con las del repositorio. [Consulta de OSV](https://google.github.io/osv.dev/post-v1-querybatch/) y [consulta por versión en PyPI](https://docs.pypi.org/api/json/#get-a-release).

El puente PHP se distribuye sin paquetes de Composer. La configuración de la aplicación está en PHP-FPM 8.4 y el paquete instalado corresponde a 8.4.28. Esa era la última versión de seguridad publicada en la serie 8.4 al hacer la consulta. [Publicación de PHP](https://www.php.net/releases/8_4_28.php).

Revisé el JSON que recibe el vecino en 812 análisis guardados. Incluí 802 del banco con el perfil anterior, ocho pruebas locales de los cuatro modos publicados y dos cargas hechas desde la web. Busqué correos, teléfonos precedidos por una etiqueta, credenciales en direcciones web, claves de OpenRouter, marcas de claves privadas, rutas locales privadas e imágenes incrustadas en base64. Ninguna respuesta coincidió con esos patrones. La búsqueda dejó fuera nombres, patentes y teléfonos sin etiqueta.

## Comentario interno de las fotos JPEG

Preparé dos copias de una foto sintética con los mismos píxeles. Una llevaba un comentario interno y una firma de autor de prueba. En el código que estaba publicado, al subir esa copia el comentario quedaba en el JPEG preparado para el proveedor. Lo comprobé en los cuatro modos con el transporte simulado. La firma del autor se omitía.

Con la corrección, las dos copias produjeron imágenes idénticas en las 30 vistas de esa prueba, entre fotos enteras y recortes. El especialista en contenedores también pasó la comparación. Los originales conservaron su orientación y sus metadatos. En las 834 fotos del banco no encontré comentarios JPEG. https://github.com/bradlymcgregorhale/ojo-urbano/issues/402

Ese día también seguí una carga de la página pública en los registros del servidor. Cloudflare devolvió la página sin servirla desde caché y Nginx registró la misma consulta por HTTP/2. Esto respalda que Cloudflare usó TLS hasta el origen en esa consulta, dado que negocia HTTP/2 con el origen mediante ALPN. El registro no informa qué regla se aplicó ni si Cloudflare validó el certificado. [HTTP/2 al origen en Cloudflare](https://developers.cloudflare.com/speed/optimization/protocol/http2-to-origin/).
