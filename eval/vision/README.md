# Pruebas de visión con OpenRouter

Esta suite envía fotos reales a los verificadores de producción y compara sus respuestas con categorías revisadas por una persona. Usa las funciones y los prompts actuales de `verificador.py`. `run.py` evalúa lecturas individuales sin cargar el clasificador local. `pipeline.py` evalúa el resultado final, con predicciones locales reales guardadas previamente.

## Reproducción del ensayo de USD 0,01

`centavo.py` aplica los últimos ajustes a la referencia local guardada. Omite revisiones de poda sin indicios de vegetación y de vereda en propiedad privada. Para voluminosos pide dos caras rígidas que se encuentren en una esquina, apoyo sobre el pavimento y corroboración del mismo objeto. Descarta el recorte de un posible cajón si queda dentro del cuerpo del contenedor y por encima de su base.

La medición está en [centavo_resultado.json](centavo_resultado.json). Coinciden todas las etiquetas de categoría revisadas en **749 de 834 fotos**. Quedan 93 diferencias de etiqueta. Se conservaron los seis controles de WhatsApp. El costo máximo de **USD 0,00999350** es simulado. El banco histórico contiene etiquetas de categoría. Los recuentos de bolsas se puntúan con referencias numéricas separadas.

En los recibos históricos, el costo varió por nivel de servicio y cantidad de tokens. En la simulación actual, 16 tokens más de salida en la primera lectura habrían puesto 70 fotos por encima de USD 0,01 antes del ajuste de poda. El ensayo de JSON compacto quedó afuera por un cambio incorrecto de escombros a recolección en un control. Falta conciliar el gasto del recorrido completo y verificar en otra muestra que la revisión de la pieza rígida recupere voluminosos.

```sh
python -m unittest eval.vision.test_centavo
python -m eval.vision.centavo --evidencia "$EVIDENCIA_VISION" \
  --lector "$LECTOR_ARCHIVADO" --corroborador "$CORROBORADOR_ARCHIVADO"
```

`EVIDENCIA_VISION` apunta al directorio privado del ensayo. Los dos lectores corresponden a claves distintas del archivo de respuestas guardadas. El programa comprueba las huellas de los recortes y devuelve un resumen sin datos de fotos individuales. Esta evaluación usa lecturas archivadas, se ejecuta sin red y queda separada de la API.

## Conciliación del costo facturado

Con `--modo prueba --ids`, podés medir una foto que todavía no tenga etiquetas revisadas. El informe conserva la respuesta y el costo. Si tampoco hay un recuento, un pedido vecinal o un servicio principal revisado, la foto queda como `sin_puntuar` y se excluye de los aciertos y las regresiones.

En una evaluación con cargos, guardá un manifiesto privado `{"casos": [...]}`. Por cada foto y recorrido (`entrada`, por ejemplo `ojo_urbano` o `bacollab`), anotá un `id` del banco, `modo`, `modo_version` y la referencia en `esperado`. Usá `true` o `false` sólo en etiquetas revisadas. Las dudas pueden quedar en `null`.

El evaluador facturado guarda `foto_sha256` con la huella SHA-256 de los bytes enviados. Para conciliar varias corridas, incluí en el mismo manifiesto sus entradas y respuestas con esa huella verificada. Las entradas de una misma ruta y versión se reúnen en `respuestas`, en orden. El informe conserva la evaluación por recorrido y suma el costo de la foto entre rutas, IDs y versiones. `fotos_sobre_el_tope` cuenta las fotos con más de USD 0,01 de gasto conocido y `maximo_conciliado_usd` toma el total de cada foto con todos sus intentos conciliados. Para los manifiestos anteriores sin huella se conserva la conciliación por recorrido.

Si revisaste el recuento de bolsas, agregá `recuento_esperado` al caso con sólo los campos revisados. Podés exigir `{"bolsas": 0}` para material suelto o `{"bolsas": null, "bolsas_minimo": [5, null], "bolsas_recuento_completo": false}` para un recuento abierto de al menos cinco. Un intervalo cerrado como `[12, 15]` incluye ambos extremos. Un campo omitido queda sin evaluar. El informe compara esos campos de la última respuesta verificada, mantiene las diferencias de recuento separadas de las categorías y deja el recuento pendiente si falta la respuesta.

En Completo (prueba), agregá `"bolsas_fuentes": 2` a `recuento_esperado` si también necesitás que dos lectores respalden el mínimo. Una respuesta anterior que omite el campo queda sin acreditar ese requisito.

En `respuestas`, incluí en orden los JSON devueltos por Completo (prueba) para esa foto. Las etiquetas, el recuento y el respaldo del pedido salen del mismo último análisis completo con verificación activa. Si sólo hay análisis parciales o sin verificación, quedan sin puntuar. El costo incluye los intentos de todas las respuestas. Las respuestas archivadas anteriores al campo `analisis_estado` siguen sirviendo para comparar etiquetas y recuento cuando contienen un resultado verificado.

En la carga web, guardá el JSON final de `/trabajos/`. Si falta el resultado, conservá el último estado del trabajo. Bacollab guarda el JSON de `/clasificar/` en `image_api_calls.response_text`. Incluí `null` si un envío se cortó sin devolver el JSON. Eso deja la conciliación pendiente incluso si otro envío terminó. Corré ambos recorridos con `CACHE_MAX=0` en una instancia de evaluación para que cada uno ejecute el análisis.

Si guardaste una respuesta de caché, incluí el resultado identificado por `consumo_api.origen_cache` en el mismo caso o en otra entrada con la misma huella, modo y versión. El informe registra cero intentos para la copia y cuenta el cargo del original una sola vez. Si falta ese origen, el costo queda pendiente.

Si una tarjeta web queda con consumo pendiente, descargá el JSON. Usá su `resultado` si está presente, aunque sea parcial. Si el resultado no llegó, usá `trabajo_aceptado`, que conserva el pedido de consumo y la versión de modo. Si faltan ambos, usá `null`. La tarjeta de Completo (prueba) conserva la descarga y deja el nuevo análisis pendiente de conciliación.

Para respuestas anteriores a `consumo_api`, podés armar `pedidos` y `etiquetas` a mano en lugar de `respuestas`. En `pedidos` vinculá cada ID del log con su número de intentos. Usá `null` si todavía no se pudo confirmar ese número. En `etiquetas` usá las claves confirmadas, `[]` si no hubo ninguna o `null` si falta el resultado.

```sh
python -m eval.vision.consumo --casos "$manifiesto" --uso "$log" --detalle "$detalle_nuevo"
```

Usá un log capturado con `OPENROUTER_LOG_USO=1` y repetí `--uso` si abarca más de un archivo. El informe suma `usage.cost` una sola vez por ID de generación, incluidos los intentos cobrados con salida inválida. Cuando faltan importes, IDs o intentos, el monto que aparece es el conocido hasta el momento. El detalle queda en un archivo nuevo, privado. La salida de la terminal muestra totales agregados y marca por separado los casos sin conciliar, los excesos de USD 0,01 y las diferencias de etiqueta. El código de salida es 1 cuando queda alguna de esas condiciones o hay casos sin puntuar, y 2 cuando el informe no se pudo generar.

Si ya guardaste los recibos de OpenRouter, agregá `--recibos "$archivo"`. Usá el JSON de [Get generation](https://openrouter.ai/docs/api/api-reference/generations/get-generation) o una lista de esas respuestas. Podés repetir la opción. El informe cruza `data.id` y `data.total_cost` con el intento identificado en el log y completa el importe si faltaba. El detalle cuenta cuántas generaciones tienen recibo. Sin un ID vinculado, el intento sigue pendiente. Si dos importes difieren para la misma generación, la herramienta devuelve un error para que se pueda revisar la diferencia. No hace consultas de red.

Si una línea trae importe sin ID de generación pero identifica el pedido, modelo, etapa e intento, el informe conserva el mínimo adicional en `costo_sin_generacion_usd`. Evita sumar dos veces los importes que pueden venir de copias del mismo intento. El pedido sigue pendiente de conciliación.

## Comprobación de regresiones del resultado final

Estas comprobaciones no hacen llamadas a OpenRouter:

```sh
.venv/bin/python pruebas.py

PYTHONHASHSEED=0 .venv/bin/python eval/vision/pipeline.py run \
  --baseline eval/vision/private/runs/20260906-preservation-core.json

PYTHONHASHSEED=0 .venv/bin/python eval/vision/pipeline.py run \
  --baseline eval/vision/private/runs/20260906-preservation-green.json

PYTHONHASHSEED=0 .venv/bin/python eval/vision/pipeline.py run \
  --baseline eval/vision/private/runs/20260906-preservation-cardboard.json

PYTHONHASHSEED=0 .venv/bin/python eval/vision/pipeline.py run \
  --baseline eval/vision/private/runs/20260906-preservation-cement.json
```

La primera referencia incluye once fotos históricas y de control. La segunda reproduce las tres lecturas originales del reporte del contenedor verde, incluidas las respuestas contradictorias. Las dos últimas protegen cartón con muebles y sacos de cemento. Una lectura nueva que casualmente acierta no reemplaza la reproducción del fallo reportado.

El runner ejecuta `servidor.procesar()` y `_publica()`: consenso, repreguntas, arbitraje, fusión y elegibilidad de escombros, más el contrato público. Solo sustituye la inferencia local por su resultado registrado y el transporte de OpenRouter por respuestas de la petición exacta. También comprueba invariantes del contrato, claves internas en la descripción y recomendaciones explícitas de reparación/reposición sin una incidencia confirmada. Estas comprobaciones de prosa no certifican cada afirmación de una descripción.

Con `--baseline`, el código de salida es `0` cuando no aparecen discrepancias nuevas, `1` cuando hay una regresión y `2` cuando la evidencia está incompleta o no es comparable. El HTML distingue "Discrepancia conocida" de "Regresión nueva" y muestra las mejoras. El JSON conserva `fail` para toda discrepancia con las etiquetas. No se cambian las etiquetas para obtener un resultado verde. T109 publica un contenedor verde de secos y el somier como voluminoso, con descripción coherente y sin reparación. T008, T050, U022 y V049 conservan sus resultados esperados.

El evaluador puntúa las etiquetas `true` y `false`. Las que figuran como `null` aparecen en el HTML como pendientes. La selección requiere al menos una etiqueta revisada por caso.

`20260906-validation-final.html` reúne las 14 fotos, todas aprobadas. Es un resumen para revisión; para replay se usan los cuatro archivos anteriores. Se validaron 648 checks y 14 cargas en el navegador local. Esta última corrección y sus pruebas dirigidas costaron US$0.024243, para un total de desarrollo de US$0.144117. Los replays finales y las cargas de navegador no hicieron llamadas pagas. La validación de cargas en producción se registra por separado.

La revisión de pesos usa `local_training.py` para conservar las puntuaciones originales sobre fotos de referencia mientras incorpora las correcciones revisadas. Cambia los dos cabezales de escombros y los tres de tipo de contenedor, manteniendo los demás cabezales, el scaler y la gravedad. El ajuste reproduce exactamente sus coeficientes. El clasificador auxiliar para materiales mixtos usa todas las etiquetas de `photo_tags`; usar sólo la etiqueta principal había omitido 106 positivos secundarios en un candidato anterior. Ese candidato quedó descartado y archivado.

No aparecieron errores nuevos frente a los pesos originales en 4267 registros de material ni en 2610 fotos etiquetadas de contenedores. Son comprobaciones retrospectivas, no una medición independiente de precisión. Las 31 fotos de control de septiembre, excluidas del ajuste, conservaron sus resultados de material: 31 correctas al umbral de 0.5. Tampoco son 31 validaciones completas de la API.

La carga en producción agregó una variante: un verificador omite el tipo de contenedor, mientras los otros dos coinciden en húmedos. Esa omisión permite abrir la misma revisión dirigida si las tres lecturas terminaron correctamente; no cambia los requisitos para confirmar verde. La variante lleva el total a 649 checks y conserva los 14 replays sin regresiones ni llamadas pagas.

T109 está incluido como corrección de entrenamiento y como regresión del pipeline, no como prueba independiente de generalización. Un puntaje local fuerte sólo abre la revisión dirigida: hacen falta dos lecturas explícitas de verde y comprobar que no haya otro contenedor húmedo separado. Los controles de contenedores negros, grises y escenas con dos tipos conservan sus resultados. Los datos, scripts reproducibles, costos y auditorías están en `private/experiments/20260906-night-container/`. Las referencias anteriores se conservan para revisar el cambio de pesos de forma explícita.

El replay sin red fija las respuestas históricas guardadas dentro de la referencia, aunque haya vencido la caché normal. Esto prueba cambios de código con evidencia constante. Un cambio de prompt que genera una petición distinta necesita nueva evidencia. Un cambio de pesos, extracción de características o dependencias invalida la predicción local; la comparación también detecta cambios de foto, etiquetas, contexto o lectura local.

Para reproducir Completo (prueba), usá el perfil `prueba` configurado en la candidata y los archivos privados de la misma ejecución:

```sh
.venv/bin/python -m eval.vision.pipeline run --modo prueba --private "$banco" \
  --ids "$caso" --respuestas-prueba "$respuestas_guardadas" --out "$informe_nuevo"
```

El comando usa la ruta real `/clasificar/` con la predicción local guardada. Cada respuesta HTTP original de OpenRouter se guarda bajo `respuestas` en un objeto indexado por SHA-256. Calculá la huella con `eval.vision.run.fingerprint` de `{"endpoint": URL, "body": JSON_de_la_consulta}`. Incluye los mensajes, la imagen, el esquema y los parámetros que recibió el proveedor. El verificador procesa los recibos archivados para aplicar sus reglas de costo y el informe registra cero cargos nuevos. Si falta alguna huella, el caso queda sin puntuar. Podés correr sin `--respuestas-prueba` para identificar qué solicitudes faltan o usar `--baseline` para reutilizar una reproducción anterior del mismo modo.

Para reproducir la cola de la página, agregá `--ruta-prueba trabajos`. El evaluador exige un trabajo nuevo, consulta `/trabajos/?id=...` y comprueba que el resultado conserve el pedido de consumo asignado al recibir la foto. El informe JSON guarda `ruta_prueba`. Usá otro nombre de salida para conservar los informes de las dos rutas.

Si hay una elección humana explícita, fijá `principal_esperado` en ese caso. Puede ser la clave del servicio confirmado o `indeterminado` si la revisión eligió que no se distingue una prioridad. Un valor ausente o `null` deja el principal sin puntuar. El informe muestra `principal_observado` y `diferencia_principal` aparte de las categorías. Para comparar el resultado se necesita la misma referencia en ambos informes y una decisión verificable en cada respuesta.

También podés fijar `contexto_esperado` en los casos con texto vecinal. Por ejemplo, `{"categorias_contexto": {"retiro_muebles": "neutral"}, "solicitudes_sugeridas": ["reparacion_vereda"]}` comprueba que el pedido de retiro queda sin confirmación visual y que el único servicio sugerido es reparar la vereda. Omití los campos y categorías que quedaron sin revisar. Usá `null` para exigir que una categoría de contexto o `reclamo_foto_estado` estén ausentes, y una lista vacía para exigir que no se proponga ningún servicio. El orden de los servicios no influye. El evaluador y la conciliación muestran el contexto aparte de las etiquetas y lo dejan sin puntuar si falta una respuesta completa con los campos revisados.

### Medición con lecturas nuevas

Para repetir la medición de las 834 fotos con el perfil de un centavo, cargá las reservas en la misma terminal que el evaluador. La decisión final y la revisión de venta usan OpenAI Flex. Las demás lecturas usan la tarifa habitual de OpenAI.

```sh
. eval/vision/perfil-centavo.env
```

Una vez definido el presupuesto, usá la candidata con `PRUEBA_RESERVAS_USD` configurado y elegí los casos por ID. La medición parte de predicciones locales guardadas y ejecuta la ruta elegida con las llamadas reales del perfil.

```sh
.venv/bin/python -m eval.vision.pipeline run --modo prueba --live --budget "$tope_del_lote" \
  --ruta-prueba trabajos --private "$banco" --ids "$caso" --out "$informe_nuevo"
```

Usá `--ruta-prueba clasificar` para la consulta directa con el contexto del caso. La medición cubre las rutas de la API. Para verificar la pantalla y los borradores, repetí los controles en el navegador y en una cola aislada de Bacollab dentro del presupuesto acordado.

El evaluador guarda cada caso y lo vincula con su pedido antes de la primera consulta al proveedor. Si se corta la ejecución, podés recuperar los cargos conocidos y dejar pendiente el total de intentos. Junto al informe quedan `.consumo.json`, `.uso.jsonl` y `.intentos.jsonl` en la carpeta privada. Los dos primeros se pueden pasar a `eval.vision.consumo`. El tercero registra las huellas y respuestas del proveedor. Podés reproducir las respuestas de un informe facturado con `--baseline`, sin usar `--live`.

Cada foto nueva requiere USD 0,01 disponibles del presupuesto del lote. El saldo se actualiza con los importes registrados. Si falta conciliar un cargo, el proveedor supera una reserva o se agota el saldo del lote, la medición se detiene y el informe identifica los casos pendientes. La reserva se calcula antes de la consulta. El importe real sólo se conoce al recibir la respuesta.

Para volver a medir una foto, conciliá primero todos sus intentos previos con `eval.vision.consumo` y pasá el archivo de `--detalle` en `--consumo-previo`. La medición busca la huella de los bytes enviados y resta el gasto anterior del centavo disponible. Si falta conciliar un importe o las lecturas base no entran en ese saldo, frena antes de enviar la foto. El informe conserva la huella del detalle previo y registra por separado el cargo nuevo y el acumulado. Para la conciliación siguiente, repetí `--casos` una vez por manifiesto y `--uso` una vez por log. Si reenviás la misma foto, el detalle suma los pedidos de todas las tandas por huella. Si incluís el mismo pedido dos veces, el comando avisa y podés corregir la lista de archivos.

Para capturar nuevas predicciones locales y completar peticiones pendientes:

```sh
PYTHONHASHSEED=0 .venv/bin/python eval/vision/pipeline.py local --ids r4-T050 r5-U003
PYTHONHASHSEED=0 .venv/bin/python eval/vision/pipeline.py run --ids r4-T050 r5-U003 --live --budget 0.50
```

`local` carga los pesos reales una sola vez, toma el candado sin terminar otro servidor y no llama a OpenRouter. El modo `run` nunca utiliza un clasificador ficticio para suplir datos faltantes. Por defecto exige las primeras lecturas ya guardadas; `--allow-initial-live` autoriza capturarlas si faltan. Las llamadas del pipeline se serializan para respetar la reserva de gasto. Una respuesta con JSON válido pero esquema inválido se registra como incompleta y se retira de la caché.

Antes de aceptar una nueva referencia, comparar el resultado con la anterior y revisar las diferencias de categorías y descripción. Conservar la referencia posterior a una corrección: volver a una referencia anterior permitiría que reapareciese un fallo ya corregido.

La colección reúne 834 combinaciones de foto y contexto, con 828 fotos: 785 revisiones de las rondas históricas, 40 revisiones de escombros de septiembre, seis variantes con contexto, el contenedor verde TC_03772 y los dos casos de cartón/muebles y sacos de cemento. Hay 86 casos difíciles y una selección habitual de 12, más los dos reportes nuevos. Las fotos, etiquetas individuales, respuestas y reportes quedan en `private/`, excluido de Git.

## Qué ejecutar cuando cambia algo

Para entrenar sólo los tres tipos de contenedor, `local_training.refine_container_heads()` parte del paquete actual y conserva sus puntuaciones sobre fotos de referencia. Recibe las características de referencia, las características revisadas y un diccionario por foto con los tres tipos y valores booleanos explícitos. Devuelve un candidato separado y los datos del ajuste. No reemplaza `model.joblib`. Mantiene el scaler, los otros 31 cabezales, los modelos auxiliares y las correcciones anteriores como punto de partida. La conservación de puntuaciones limita los cambios, pero no garantiza que las decisiones de contenedores permanezcan iguales.

Para probar fotos completas junto con recortes, uso `view_training.view_features()` con embeddings y puntuaciones del modelo de origen congelados. `fit_view_classifier()` aprende una categoría por vez desde la etiqueta de la foto, sin asignar automáticamente esa etiqueta al primer recorte. Puedo agregar etiquetas de recortes comprobados y dejar los demás como desconocidos (`NaN`). `predict_view_classifiers()` combina las vistas válidas y devuelve las probabilidades por foto. El candidato es separado: este módulo no modifica los pesos ni la API.

En cada partición excluyo todas las vistas y etiquetas de recortes de las fotos que se van a evaluar. Agrupo escenas relacionadas cuando tengo evidencia, pero un hash distinto o la falta de coordenadas no prueban que sean escenas independientes. Los ejemplos revisados durante el desarrollo no sustituyen una nueva validación ciega.

Antes de ajustar, excluir fotos de validación y duplicados de la referencia y del entrenamiento. Seleccionar configuraciones con las fotos de desarrollo; usar las fotos protegidas para detectar regresiones. Medir el conjunto completo de tipos por foto: omitir un contenedor o agregar uno inexistente cuenta como error. El objetivo es al menos 90% en fotos independientes, además de conservar los casos protegidos. Una exactitud por etiqueta, un resultado sobre fotos de entrenamiento o una selección repetida sobre el mismo benchmark no demuestra ese objetivo.

Las pruebas del ajuste y de la suite se ejecutan sin llamadas pagas:

```sh
.venv/bin/python -m unittest eval.vision.test_runner eval.vision.test_view_training
```

Los experimentos de contenedores, sus características reutilizables y sus resultados quedan en `private/container-training/`. Conservar los pesos de origen, las etiquetas, los hashes de las fotos y la configuración junto a cada candidato para poder reproducirlo. Un candidato con regresiones queda fuera de producción aunque mejore el promedio.

| Cambio | Comprobación |
| --- | --- |
| Lógica de consenso, filtros o presentación | `pruebas.py`, sin API. Los tests de esta carpeta comprueban también caché, presupuesto y puntuación sin API. |
| Prompt de identificación de contenedores | Fotos de contenedores con `--live`; se reutilizan únicamente peticiones idénticas. |
| Pregunta que distingue un contenedor verde de otro de húmedos | `--stage container-contrast --live`: foto del verde y control con verde y gris. |
| Rúbrica general de visión o cambio de modelo | Las 12 fotos habituales con `--live --fresh`; ampliar después a los casos difíciles afectados. |
| Comprobación periódica más amplia | `--suite difficult` o `--suite all`, en grupos por tema y con presupuesto explícito. |

`initial` evalúa la primera lectura de cada modelo. `container-contrast` llama a la repregunta real con su descriptor canónico y el contraste actual. No son una ejecución completa del consenso, del árbitro o de la descripción final. La gravedad queda como dato histórico, sin puntuarla como si fuese la gravedad del resultado final. Los fallos conocidos se muestran como fallos, sin convertirlos en aciertos esperados.

## Uso

Desde la raíz del proyecto:

```sh
# Sin solicitudes a OpenRouter.
.venv/bin/python -m unittest discover -s eval/vision -p 'test_*.py' -v
.venv/bin/python eval/vision/run.py plan

# Primera ejecución habitual: hasta 36 peticiones, 12 fotos y tres modelos.
.venv/bin/python eval/vision/run.py run --live --budget 0.50

# Repetir con las respuestas guardadas. No hace solicitudes de red.
.venv/bin/python eval/vision/run.py run

# Solo el contraste de contenedores: seis peticiones como máximo.
.venv/bin/python eval/vision/run.py run --stage container-contrast --live --budget 0.10

# Un grupo afectado por un cambio. Sin --limit se selecciona todo el grupo.
.venv/bin/python eval/vision/run.py plan --suite difficult --tags escombros --limit 10
.venv/bin/python eval/vision/run.py run --suite difficult --tags escombros --limit 10 --live --budget 0.50

# Nueva lectura real, aunque exista una respuesta guardada.
.venv/bin/python eval/vision/run.py run --suite all --ids green-TC03772 r4-T044 --live --fresh --budget 0.10

# Comparar dos reportes sin pagar solicitudes adicionales.
.venv/bin/python eval/vision/run.py compare /ruta/before.json /ruta/after.json
```

Los modelos predeterminados son `openai/gpt-5-mini`, `google/gemini-3.5-flash-lite` y `openai/gpt-5.6-luna`. `--models` permite elegir uno o varios. El comando lee la credencial de OpenRouter del `.env` del proyecto cuando existe; no la guarda en los reportes.

Cada ejecución produce JSON, una página HTML con fotos y discrepancias, y un registro de solicitudes. El JSON incluye resultados por modelo, tema y categoría, omisiones, falsos positivos, respuestas originales, proveedor, identificador de respuesta y costo. Los archivos reciben nombres únicos; no se sobrescribe una referencia existente.

El código de salida es `0` si todas las categorías revisadas pasan, `1` si hay discrepancias y `2` si faltan respuestas o fotos, hay errores, o se alcanzó el presupuesto. La comparación detecta errores nuevos aunque una foto ya tuviera otro fallo. Fotos, etiquetas o contextos distintos se marcan como no comparables.

## Cómo se limita el gasto

La ejecución predeterminada es sin red. `--live` habilita OpenRouter. Las llamadas son secuenciales, sin reintentos automáticos, y se registra `usage.cost` de cada respuesta, incluso si el contenido resulta inválido. El campo corresponde al costo informado por OpenRouter en su [documentación de uso](https://openrouter.ai/docs/cookbook/administration/usage-accounting).

El umbral predeterminado es US$0.50. Antes de cada solicitud se reserva US$0.03 con `--reserve`; si el saldo restante no alcanza, no se inicia esa solicitud. Un costo desconocido o mayor que la reserva detiene las siguientes llamadas. Si no se conoce el costo, se contabiliza la reserva y el reporte marca `billing_uncertain`.

Este control limita la admisión de solicitudes; no es un límite de facturación impuesto por OpenRouter. Una solicitud en curso podría superar la reserva. Al elegir modelos más caros, hay que aumentar la reserva y revisar el presupuesto. Para un límite externo estricto, hace falta configurarlo también en la cuenta o clave del proveedor.

La caché se identifica con el modelo, endpoint, mensajes completos, imagen procesada exacta, contexto, temperatura, semilla, configuración de proveedor y límite de tokens. Cambiar cualquiera de esos valores obliga a una nueva lectura con `--live`. Las respuestas vencen a los siete días, configurable con `--max-age-days`. Los errores y respuestas truncadas no se reutilizan. `--fresh` ignora la caché.

Una respuesta reutilizada permite comprobar el procesamiento de evidencia guardada sin pagar otra lectura. No demuestra que el modelo siga respondiendo igual hoy. Los cambios de prompts requieren peticiones nuevas. Cuando una comparación fresca muestra un cambio pequeño o inesperado, conviene repetir esas mismas fotos antes de atribuirlo al cambio de código.

## Casos y etiquetas

Los grupos cubren subtipos y contenedores inventados, daños reales y aparentes, tapas trabadas, desbordes, cartón frente a madera, mantas frente a colchones, mobiliario urbano, objetos secundarios, escombros omitidos o falsos, bolsas opacas, propiedad privada, poda y escenas nocturnas. `plan --suite all` muestra el conjunto seleccionado. Se pueden combinar etiquetas con `--tags`; la selección coincide con cualquiera de ellas.

Solo se puntúan claves marcadas explícitamente `true` o `false` por una persona. Una clave ausente significa que no fue revisada. Las predicciones adicionales quedan visibles como `unreviewed_predictions`, sin asignarles un falso positivo automáticamente. Por eso, un caso que pasa no certifica todas las afirmaciones del modelo.

Las fotos idénticas se agrupan por SHA-256 y contexto. Si dos revisiones discrepan, esa categoría queda fuera de la puntuación. La etiqueta de voluminosos de T053 está en conflicto entre la revisión guardada y el registro posterior. La interpretación incierta de escombros de septiembre T009 tampoco se puntúa. El conjunto inicial conserva estas limitaciones y no utiliza respuestas de los modelos como verdad de referencia.

Para agregar un fallo nuevo, guardar la foto original y un JSON de expectativas revisadas, por ejemplo:

```json
{
  "contenedor_secos": true,
  "contenedor_humedos_lateral": false,
  "recoleccion": true
}
```

```sh
.venv/bin/python eval/vision/run.py add \
  --photo /ruta/foto.jpg --id contenedor-nuevo-001 \
  --expected /ruta/expectativas.json --tags contenedores contenedor_fantasma \
  --note 'Un contenedor verde; el modelo confundió su carga lateral con residuos húmedos.'

.venv/bin/python eval/vision/run.py run --suite all --ids contenedor-nuevo-001 --live
```

`add` no llama a la API. Conserva las altas en `private/additions.json` para futuras importaciones. Rechaza identificadores o fotos/contextos duplicados; una etiqueta existente debe reconciliarse explícitamente. Usar `--smoke` solo para casos representativos que deban integrar cada ejecución habitual. Agregar también una foto de control cuando una corrección pueda ocultar un caso verdadero.

Para corregir etiquetas existentes después de una revisión humana:

```sh
.venv/bin/python eval/vision/run.py review --file eval/vision/private/review-20260906.json
```

El archivo contiene una lista de revisiones con `case`, `photo_sha256`, `context`, `reviewed_at`, `source`, `note` y `labels`. Cada etiqueta es `true`, `false` o `null` (incierta, sin puntuar). Solo se modifican las claves indicadas. Las revisiones quedan en `private/reviews.json`, se reaplican al importar y conservan las etiquetas previas por caso. Las notas no se envían como contexto al modelo. Una foto o contexto distintos invalidan la revisión.

La revisión humana del 6 de septiembre corrige T109 a secos y cama descartada, agrega el negativo de escombros en U022 y deja subtipo/recolección de T050 sin puntuar hasta aclararlos. T008 conserva reparación; V049 conserva escombros y recolección. El reporte previo se mantiene: una comparación con etiquetas distintas se marca no comparable, nunca como mejora de código. La referencia `20260906-pipeline-review-guard.json` usa estas etiquetas revisadas con las mismas respuestas registradas, sin nuevas llamadas.

## Reconstruir la colección privada

```sh
.venv/bin/python eval/vision/run.py prepare \
  --reviews-root ../bacollab-vision \
  --september-root /ruta/ojo-urbano-validacion-escombros-20260905 \
  --green-photo /ruta/TC_03772.JPG
```

La importación solo lee revisiones marcadas como terminadas, copia las fotos y conserva la procedencia y el hash de cada revisión. Informa fuentes faltantes y conflictos. No hace llamadas a OpenRouter. Una instalación sin esas fuentes no tiene la colección completa, aunque pueda ejecutar una selección disponible.

## Evidencia del ejecutor de inventario

`evaluar_inventario.py` conserva los bytes recibidos en
`evidencia/<id>/respuesta.bin` antes de decodificar JSON o llamar al intérprete.
El archivo `registro.json` de esa carpeta vincula la tarea con las huellas del
plan, las tareas, la foto y el cuerpo de la solicitud. También registra el estado
HTTP y la etapa del error cuando corresponda. No guarda la clave ni los
encabezados de autorización. Los cuerpos recibidos son evidencia privada y no
deben incorporarse a git.

Un error HTTP conserva su cuerpo si pudo leerse. Un fallo de transporte puede
dejar solo el registro del error o un cuerpo parcial, identificado como tal.
El registro inicial también permite identificar el intento si la ejecución se
interrumpe. Si falla la escritura del cuerpo, el registro indica
`respuesta_conservada=false` cuando todavía puede escribirse en disco.
Un error de JSON mantiene el intento pendiente. En esos casos hay que revisar la
evidencia y conciliar el consumo antes de otro envío; borrar `activo` o la carpeta
de evidencia no constituye una conciliación.

Si falla el intérprete, `<id>.json` conserva la respuesta original y
`interpretado.estado=error_interpretacion`. El ejecutor registra el consumo
conocido una sola vez y detiene la fase. Si faltan costo o tokens válidos,
mantiene una reserva incierta y bloquea nuevas solicitudes. Corregir el intérprete
permite revisar la respuesta guardada sin volver a enviar la foto; este ejecutor
no realiza esa recuperación automáticamente. Los casos exitosos conservan su
respuesta e interpretación, con una referencia adicional a la evidencia.
El ledger se lee después de adquirir el bloqueo exclusivo para conservar el
gasto registrado por otra ejecución antes de ese bloqueo.
