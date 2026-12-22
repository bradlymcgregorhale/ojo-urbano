# Ojo Urbano

Ojo Urbano es una API en Python que clasifica fotos de incidencias urbanas. Reconoce residuos en la vía pública, escombros, objetos voluminosos, contenedores y cestos, baches, veredas, vehículos, plagas, poda, volquetes y las demás categorías de [`categorias.json`](categorias.json), 46 en total.

El clasificador local es un modelo de código abierto que entrenamos nosotros: embeddings de CLIP, DINOv2 y SigLIP2 con un cabezal de regresión logística multietiqueta, sobre miles de fotos callejeras etiquetadas a mano. Se ejecuta en el mismo equipo donde está instalada la API y no envía la foto a ningún servicio externo. Si configurás una clave de [OpenRouter](https://openrouter.ai), hasta tres modelos de visión revisan la misma imagen y la API cruza esas lecturas con el modelo local antes de publicar una categoría.

## Arranque rápido

Hace falta Python 3, un entorno virtual y varios GB libres en disco para los embeddings. Los modelos se descargan una sola vez.

```bash
git clone https://github.com/bradlymcgregorhale/ojo-urbano.git
cd ojo-urbano
python3 -m venv .venv
source .venv/bin/activate      # en Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env           # en Windows: copy .env.example .env
```

Para obtener una clasificación completa, editá `.env` y cargá `OPENROUTER_API_KEY`. Sin esa clave el servidor arranca y ejecuta el modelo local, pero no publica categorías: `problemas` queda vacío porque falta la verificación.

```bash
python servidor.py
```

La primera ejecución descarga CLIP, DINOv2 y SigLIP2. Tarda y necesita varios GB de disco y de RAM; en un equipo con poca memoria libre se nota.

Cuando termine de cargar, abrí http://127.0.0.1:8080 y arrastrá una foto. La portada permite subir varias y descargar un CSV al finalizar.

También podés llamar a la API con curl:

```bash
curl -s -F "file=@foto.jpg" -F "contexto=vidrios rotos en la vereda" http://127.0.0.1:8080/clasificar
```

O usar el cliente de ejemplo:

```bash
python examples/ejemplo.py foto.jpg
```

Una clasificación en Completo tarda entre 25 y 60 segundos; los otros modos, menos (ver [Modos de análisis](#modos-de-análisis)).

## Estructura y pruebas

Las pruebas están en `tests/`, las herramientas manuales en `tools/` y el cliente en `examples/`. El mapa, las dependencias internas y los comandos de prueba y despliegue están en [docs/estructura.md](docs/estructura.md). `python pruebas.py` conserva el comando de pruebas sin consultas externas ni pesos.

## Qué pasa con una foto

La API recibe la imagen y, si existe, el texto escrito por quien reporta en el campo `contexto`.

El modelo local procesa la foto en el mismo equipo donde está instalada la API. Combina embeddings de CLIP, DINOv2 y SigLIP2 con un clasificador multietiqueta de regresión logística, entrenado con miles de fotos callejeras etiquetadas a mano. También estima una gravedad de 1 a 5.

Si configuraste OpenRouter, uno, dos o tres modelos de visión según el modo (según las listas de `.env`) evalúan la misma imagen con una rúbrica por categoría. La confirmación visual necesita al menos dos fuentes. La aceptación contextual de escombros, explicada abajo, es una excepción. El modelo local participa como una fuente y sus puntuaciones aparecen por separado en `modelo_local`.

Una detección sostenida por una sola fuente aparece en `posibles`. DeepSeek actúa como árbitro de texto cuando hay desacuerdos y deja el motivo en la respuesta. Por defecto no convierte una detección aislada en problema confirmado, porque las mediciones no mostraron una mejora.

El contexto también participa en la decisión. Si la foto no muestra lo que la persona describió, el reclamo se arma a partir del texto y los hallazgos visuales pasan a `descartados_por_foto`. Sin contexto, se informa lo que aparece en la imagen.

Escombros tiene una excepción a ese ruteo textual: la foto debe mostrar bolsas chicas o material suelto en espacio público. Una afirmación del vecino puede aclarar el contenido oculto, pero no habilita un retiro dentro de propiedad privada ni de bolsones grandes de obra.

Hay categorías que el modelo local no conoce, entre ellas `vehiculo_mal_estacionado` y `columna_poste_cable`. En esos casos la detección depende de los modelos de visión y necesita coincidencia entre dos fuentes.

## Modos de análisis

Cada foto se analiza en uno de tres modos. Se elige por foto, con el campo `modo` del formulario o con el selector de la portada, y define cuántos lectores externos miran la imagen, qué comprobaciones se hacen y cuánto cuesta. El modelo local participa en los tres y la regla de dos fuentes para confirmar una categoría no cambia.

| | Económico (`bajo`) | Equilibrado (`medio`) | Completo (`alto`) |
|---|---|---|---|
| Lectores de visión | 1 | 2 | 3 |
| Árbitro de texto | no | sí | sí; puede ver la foto con `ARBITRO_VE_FOTO` |
| Especialista de contenedores | no | no | sí, con `CONTENEDORES_ESPECIALISTA=1` |
| Lectura de patente, relación con el contenedor, subtipo y postes | no | sí | sí |
| Alcance de escombros | no | sí | sí |
| Ámbito, calidad y encuadre | no se evalúan | los dos lectores tienen que coincidir | ámbito por unanimidad; calidad y encuadre por mayoría |
| Comparación de prioridad | no | no | sí, si los lectores no coinciden |
| Costo observado por foto | USD 0,003 a 0,007 | USD 0,006 a 0,008 | USD 0,015 a 0,05 |

Completo es el modo por defecto y el único que recorre todas las etapas. Tarda entre 25 y 60 segundos por foto. Es el que conviene para publicar un resultado o para corroborar lo que otro modo dejó pendiente.

Equilibrado usa dos lectores y el árbitro de texto. Puede confirmar categorías con la misma regla de dos fuentes, pero no tiene especialista de contenedores ni comparación de prioridad, y las comprobaciones de calidad y encuadre necesitan que los dos lectores coincidan.

Económico usa un solo lector y ninguna etapa que exija dos. Como una categoría se confirma con dos fuentes y el modelo local solo cuenta cuando supera su umbral, casi todo lo que ve ese lector queda en `posibles`. Por eso su respuesta trae una `conclusion` con `estado: "preliminar"` cuando hay indicios sin corroborar: describe qué vio el lector y pide corroboración, sin publicarlo como problema confirmado. Sirve como filtro barato antes de un análisis en Completo, o para revisar a mano.

En `.env.example` están las opciones de OpenRouter. Las revisiones dirigidas de Completo usan los lectores del modo si no se define su lista. Para fijar otra lista, usá `VERIFICADORES_RESIDUOS`, `VERIFICADORES_CUBIERTA`, `VERIFICADORES_CORDON`, `VERIFICADORES_VEREDA`, `VERIFICADORES_FRAGMENTOS` o `VERIFICADORES_PRESENCIA_CONTENEDOR`. Configurá `ARBITRO`, `PRIORIDAD_COMPARACION_MODELO`, `MODELO_CONTENEDORES` y `LECTORES_CHAPA` para las consultas correspondientes.

Las comprobaciones que un modo no ejecuta aparecen en `analisis_limitaciones` (`modo_reducido`, `especialista_desactivado`, `corroboracion_insuficiente`) y las categorías que quedaron sin corroborar por esa omisión pasan a `posibles`; no se bajan los requisitos de evidencia para compensar. Cada respuesta lleva `modo` y `modo_version`, y la caché distingue los modos entre sí. Los lectores de cada modo se configuran con `VERIFICADORES_BAJO`, `VERIFICADORES_MEDIO` y `VERIFICADORES_ALTO`; un modo sin lista válida figura como no disponible en `GET /salud`.

La página de carga abre en Completo (prueba). También podés enviar `modo=prueba` a `/clasificar` y `/trabajos`. Si mandás un comentario, el pedido queda en `categorias_contexto` y la foto se clasifica por su evidencia visual. El modo devuelve la suma de los cargos informados en `costo_api`. Si algún intento no informa el importe, `costo_api_completo` es `false` y el total queda pendiente de conciliación. Configurá `VERIFICADORES_PRUEBA` con tres lectores distintos en este orden: decisión, consultas dirigidas y segundo lector para el alcance de escombros.

Para conciliar los cargos de Completo (prueba), `consumo_api.pedido` identifica el pedido y `consumo_api.intentos` informa cuántas consultas hizo, aunque alguna haya fallado. `/trabajos` devuelve el identificador al encolar la foto. El total de intentos queda en `null` mientras el trabajo no tenga resultado. Si la respuesta viene de caché, el pedido informa cero intentos y `consumo_api.origen_cache` identifica el análisis cuyo resultado y costo histórico se muestran.

### Reserva por foto

Para evaluar Completo (prueba) con un límite de admisión de USD 0,01, configurá `PRUEBA_RESERVAS_USD` como un objeto JSON con un importe máximo estimado por consulta para cada etapa. Incluí `prueba_decision`, `prueba_inicio`, `prueba_retiros`, `prueba_contenedores`, `prueba_tipos`, `prueba_alcance`, `rama_desprendida` y `leer_chapa`. Usá importes positivos medidos para los modelos y las solicitudes de la evaluación. Para una etapa con varios lectores, usá el mayor importe por consulta observado en ese grupo. Decisión, inicio y retiros tienen que caber juntos en el centavo. Un objeto incompleto o inválido deshabilita el modo. Al cambiar las reservas, cambia `modo_version`.

La reserva opcional `prueba_venta` permite revisar una foto sin hallazgos cuando el modelo local detecta indicios de un puesto callejero. El lector de decisión vuelve a mirar la foto y dos detalles para distinguir la mercadería que se ofrece en la calle de una vidriera o de pertenencias. La revisión usa el saldo que queda después de las lecturas principales.

En Completo (prueba), el lector vuelve a mirar la foto si hay dudas sobre el contenido de las bolsas o si dos lecturas ubican una pila en la vía pública y falta identificar el material. Una dirección con altura en el comentario permite la misma revisión. Si el vecino pide un retiro, se evalúa ese pedido con la foto.

La lectura de retiros tiene hasta 2.100 tokens de salida si el modelo local da al menos 0,50 a recolección y a escombros, o si escombros alcanza 0,98 y `escombros_mixtos` llega a 0,95. Si la decisión general atribuye las bolsas a recolección, se revisa la carga. Para cambiar esa decisión sin otra lectura que confirme la pila, hacen falta al menos dos bolsas, incluso si están a medio llenar. Con `PRUEBA_RESERVAS_USD`, el límite se mantiene en 1.400 tokens y la revisión de carga requiere una reserva de `prueba_carga` y saldo suficiente.

En Completo (prueba) sin reservas, cuando las bolsas ya figuran para recolección, el lector revisa la foto entera con hasta 1.600 píxeles en el lado mayor. En la misma consulta distingue la pila de obra de los residuos que están aparte. Una botella aislada o unos restos sueltos junto a la pila no justifican un segundo retiro.

En las pilas de bolsas llenas o superpuestas, el lector busca material de obra a la vista. Si el contenido está tapado, hace falta polvo de obra. Además, se tienen que ver aristas duras o varios sacos parejos, compactos y parados. El lector debe considerar probable que la carga sea de obra. Una bolsa traslúcida requiere material visible. Los bolsones con asas de izado quedan afuera.

Para las bolsas opacas a medio llenar que ya estaban en duda o cuya pila corroboraron dos lectores, se mantiene el criterio anterior. Alcanza con que la lectura no indique residuos comunes ni material incompatible. Si se confirma la carga, la API devuelve `retiro_escombros` con una fuente. La recolección se conserva cuando hay residuos aparte, por ejemplo, cajas descartadas sobre el contenedor. En Completo se mantiene la regla para bolsas opacas a medio llenar en la vía pública cuando las tres lecturas de alcance ubican la pila sin residuos comunes aparte.

En el perfil público de Completo (prueba), si la primera lectura señala bolsas para recolección y tanto esa lectura como la de retiros reconocen poda, la decisión final revisa ambos grupos en la misma foto. Si ve bolsas cerradas descartadas aparte de las ramas sueltas, propone los dos retiros. Las bolsas con restos vegetales visibles o con cartel de retiro programado corresponden a poda.

`leer_chapa` también admite un objeto con un importe por identificador de modelo de `LECTORES_CHAPA`. La lectura se inicia cuando todos los lectores del recorte tienen una reserva y la suma cabe en el saldo restante.

El flujo guarda saldo para la decisión mientras corre las lecturas previas. Antes de cada apoyo o reintento, toma en cuenta lo cobrado y lo reservado por los pedidos en curso. Si la revisión de alcance o de chapa requiere varios lectores, las consultas se admiten como grupo. Si falta un importe o se excede la reserva, detiene las llamadas siguientes. El JSON marca el resultado parcial con el motivo en `analisis_limitaciones`. La reserva controla qué consultas empiezan. El importe final de una consulta ya enviada lo informa el proveedor.

En una evaluación, enviá una vez cada foto y esperá el resultado del mismo trabajo. Si falta conciliar un intento, guardá su estado antes de volver a enviarla. Sumá los cargos de todos los intentos de esa foto con [el informe de conciliación](eval/vision/README.md#conciliación-del-costo-facturado).

## Dónde ayuda el modelo local

Su aporte más claro está en la identificación de contenedores. Detecta si hay uno y distingue entre húmedos de carga lateral, húmedos de carga bilateral y secos. En las fotos etiquetadas, la presencia y el tipo alcanzan F1 0,97.

Los modelos de visión confunden seguido los contenedores laterales con los bilaterales. El modelo local ayuda a desempatar y, ante un desacuerdo fuerte, puede corregir incluso un voto unánime equivocado. También reduce falsos contenedores, como una bolsa verde interpretada como uno de secos junto a un contenedor real.

Si dos verificadores ven un contenedor verde y uno solo lo clasifica como húmedos, el modelo local puede precisar la pregunta de seguimiento: se busca un contenedor de húmedos físicamente separado del verde. Esto requiere un puntaje local de secos de al menos 0,95, uno de húmedos de hasta 0,05 y una diferencia de al menos 0,95. Si algún verificador ya vio ambos tipos, se conserva la pregunta habitual. El puntaje no descarta el contenedor: los otros verificadores tienen que revisar la foto. Se usa la misma llamada de seguimiento, sin agregar otra pasada.

La tarjeta muestra el tipo de contenedor detectado antes de la descripción. Si se confirman varios tipos, los enumera; las presencias sin confirmar quedan en el detalle.

El estado del contenedor, por ejemplo si está lleno, roto o tiene la tapa trabada, queda principalmente a cargo de los modelos de visión. "Lleno/desbordado" es el punto con menor precisión.

El otro caso importante es el de los escombros embolsados, en especial bolsas de cascote fotografiadas de noche y sin material visible. En una prueba con 7 modelos de visión no hubo detecciones. El modelo local sí pudo separarlas de las bolsas de basura.

Cuando el modelo local tiene suficiente confianza y los verificadores ya confirmaron una pila como `recoleccion` o `retiro_muebles`, la API puede promover `retiro_escombros` con `reclasificado_por: "modelo_local"`. Un puntaje local cercano a cero se toma como señal para reentrenar, no para cambiar el prompt. Esta fusión se desactiva con `FUSION_ESCOMBROS=0`.

Después de la fusión y del ruteo textual, `politica_escombros.py` aplica una revisión de alcance. Se activa cuando ya hay una categoría candidata, el puntaje local de escombros llega a 0,70 o el texto menciona escombros, cascotes o restos de obra. Consulta a los verificadores con un prompt corto, sin votos anteriores ni puntajes locales. Hace falta que al menos dos modelos distintos vean una presentación y ubicación elegibles, sin una respuesta que las contradiga. Las bolsas chicas al lado de un bolsón se evalúan por separado.

Si una revisión completa discrepa sobre el material visible de una pila pública y la recolección ya tenía dos fuentes visuales, esa recolección puede conservarse en `posibles`, sin confirmar ninguno de los servicios. `verificacion_escombros.requiere_revision: true` identifica este conflicto y la página pide revisar el tipo de residuos. No habilita retiros automáticos ni evita las exclusiones por bolsas opacas, ubicación privada o bolsones de obra.

También se conserva `retiro_escombros` como posible cuando el local puntúa al menos 0,95 y una revisión externa describe material de obra visible en bolsas parcialmente cerradas, mientras las demás no logran distinguirlo. La revisión debe estar completa, coincidir en ubicación pública y bolsas chicas, y no contener material incompatible ni afirmaciones del vecino. Una sola observación no confirma el retiro. Si no hay basura independiente corroborada, la recolección de esas bolsas también queda pendiente. El diagnóstico informa `escombros_visibles_sin_corroborar` y, cuando corresponde, `recoleccion_pendiente_por_material`, conservando las observaciones originales.

Si el vecino afirma que las bolsas contienen escombros y la foto es compatible, puede aceptarse ese dato. No alcanza una pregunta, una suposición, una negación ni una orden de clasificación. Ver cartón en una bolsa tampoco revela el contenido de las demás. Cuando el material sigue oculto, el resultado lleva `origen: "contexto_vecinal"`, una fuente y `confianza: "baja"`; los votos originales siguen disponibles en `modelos`. Una afirmación falsa sobre bolsas opacas puede pasar este control. El sistema no puede comprobar su contenido desde la foto.

Un caso de alcance privado, limitado a bolsones grandes o indeterminado no puede aceptarse otra vez por la fusión local ni por el texto. La misma pila tampoco se reasigna a recolección común, muebles o poda. Se conservan otros residuos públicos sólo si la revisión los identifica aparte. Un fallo de la revisión impide guardar la respuesta en caché.

El código de veredas `154014` corresponde a otro reclamo: restos o vallados abandonados por obras de empresas de servicios públicos que dificultan el paso. Si aparece como alternativa, una revisión corta del texto comprueba esas condiciones. "Escombros de una refacción" no alcanza. Un reclamo genuino por esa obra se conserva aunque haya un bolsón excluido del retiro de higiene; una sugerencia sin respaldo queda fuera de `problemas` y `categorias_contexto`.

Las veredas, los vehículos, la ocupación, las plagas y la luminaria dependen principalmente de los modelos de visión.

## Tecnología

El servicio está escrito en Python.

- FastAPI y uvicorn exponen la API desde `servidor.py`. La página de demostración está embebida en ese archivo, sin una interfaz separada.
- `model.joblib` contiene el modelo local: embeddings de CLIP, DINOv2 y SigLIP2, un scaler, un OneVsRest de regresión logística y un regresor de gravedad. Se ejecuta en CPU con PyTorch, transformers, sentence-transformers, scikit-learn, joblib y Pillow.
- `verificador.py` hace las llamadas a OpenRouter. Los modelos de visión trabajan en paralelo. DeepSeek interviene como árbitro de texto porque sus modelos en OpenRouter no aceptan imágenes.
- Los criterios por categoría y las pasadas dirigidas están en [`prompts/`](prompts/README.md), junto con las instrucciones del árbitro y del análisis de texto.
- [`categorias.json`](categorias.json) contiene las 46 categorías propias. [`prestaciones.json`](prestaciones.json) contiene el catálogo completo de la Ciudad usado para interpretar el texto del vecino.

## API

### `POST /clasificar`

Si el texto pide ocupación de la vereda o del espacio público y apunta a un local comercial,
`reclamo_foto` devuelve un `estado` de `compatible`, `no_corresponde` o `sin_evidencia`.
En `servicios` aparecen `ocupacion_comercial` cuando hay productos visibles ofrecidos a la venta
(`118001`), `obstruccion` cuando hay un elemento que ocupa el paso (`118020`), o ambos si se
trata de elementos distintos. La foto compatible también propone los servicios en
`solicitudes_sugeridas` para confirmar. Si falta respaldo de ocupación, `reclamo_foto.servicios`
queda vacío. En Completo (prueba), un pedido mixto puede conservar otros servicios solicitados
que la foto sí respalda. Sin pedido de ocupación, el análisis sigue usando las señales de la foto.

Recibe `multipart/form-data` con estos campos:

- `file`: la foto.
- `contexto`: texto opcional de hasta 2000 caracteres. Lo que pasa de ese tope se recorta; el pedido no falla.
- `modo`: `bajo` (Económico), `medio` (Equilibrado), `alto` (Completo) o `prueba` (Completo de prueba). Se envía como campo del formulario; si lo omitís, se usa `alto`. Qué hace cada uno está en [Modos de análisis](#modos-de-análisis).
- `verificar`: `auto`, `1` o `0`. El valor por defecto es `auto`, que verifica cuando hay una clave configurada. `1` fuerza la verificación y `0` devuelve una respuesta degradada, sin clasificación.

Los modelos usan `contexto` para interpretar la imagen y decidir si respalda lo que se describió. La API nunca devuelve ese texto porque puede contener nombres o patentes.

Un `modo` vacío, desconocido o enviado en la URL devuelve `422`. Un modo conocido
pero no configurado devuelve `503`, incluso con `verificar=0`. No se sustituye
por otro modo. Si el formulario repite el campo escalar, se toma el último;
`modo[]` y los archivos enviados como `modo` se rechazan.

Cada resultado incluye `modo`, `modo_version`, `analisis_estado` y
`analisis_limitaciones`. `completo` indica que terminaron las etapas previstas
para ese modo; no garantiza que todas las categorías estén confirmadas.
`parcial` indica una etapa fallida o una revisión pendiente, y
`sin_verificacion` indica que no hubo verificación externa. Las limitaciones
explican las omisiones o la falta de corroboración. Los trabajos conservan
su modo y versión desde la creación, también al consultar un error.

La caché distingue foto, contexto normalizado, `verificar`, modo y versión de
la configuración. Los resultados parciales de Económico y Equilibrado no se
guardan; Completo conserva su política de caché. Un resultado reutilizado conserva los
tokens y el costo del análisis original.

```bash
curl -s -F "file=@foto.jpg" -F "contexto=vidrios rotos en la vereda" http://127.0.0.1:8080/clasificar
```

Ejemplo de respuesta:

```json
{
  "version": "10",
  "hay_problema": true,
  "hay_reclamo": true,
  "gravedad_maxima": 3,
  "problemas": [
    { "key": "recoleccion", "nombre": "Recolección de residuos", "gravedad": 3,
      "fuentes": 3 }
  ],
  "descripcion": "Bolsas de residuos y cajas de cartón acumuladas en la vereda junto a un contenedor negro de húmedos.",
  "categorias_contexto": [
    { "key": "desratizacion", "nombre": "Desratización / control de plagas en la vía pública",
      "respaldo_visual": "neutral", "fuentes": 2, "de": 3 }
  ],
  "foto_valida": null,
  "foto_valida_estado": "sin_contexto",
  "descartados_por_foto": [],
  "posibles": [
    { "key": "reparacion_cesto", "nombre": "Reparación de cesto papelero", "gravedad": 2,
      "fuentes": 1, "origen": "foto",
      "arbitro": "rechazar", "motivo": "Sin evidencia visual suficiente: las demás descripciones no mencionan ningún cesto." }
  ],
  "elementos_detectados": [
    { "key": "contenedor_humedos_lateral", "nombre": "Contenedor de húmedos, carga lateral" }
  ],
  "en_duda": [],
  "verificacion_activa": true,
  "modelos": [
    { "modelo": "openai/gpt-5-mini", "ok": true, "sin_problema": false, "foto_corresponde": null,
      "categorias": [ { "key": "recoleccion", "gravedad": 3, "evidencia": "bolsas y cajas fuera del contenedor" } ],
      "descripcion": "..." }
  ]
}
```

### Campos de la respuesta

- `hay_problema` indica que hay por lo menos un problema confirmado. Siempre cumple `hay_problema == bool(problemas)`. `gravedad_maxima` resume solamente esas entradas.
- `hay_reclamo` indica que hay algo para tramitar, esté confirmado por la foto o no. Siempre cumple `hay_reclamo == bool(problemas or categorias_contexto)`. Puede ser `true` mientras `hay_problema` es `false` si el texto pide algo que la foto no confirma.
- `problemas` contiene lo que se reporta, con gravedad de 1 a 5 y la cantidad de `fuentes`. La confirmación visual requiere al menos 2 fuentes; el retiro de escombros basado en testimonio puede tener una sola, identificada como contexto. El clasificador local cuenta para el consenso. Sus detecciones aisladas no se convierten en incidencias publicadas.
- Una entrada de `problemas` puede traer `codigo`, correspondiente a una prestación del catálogo de la Ciudad, en lugar de `key`. Para aceptar ambos formatos usá `p.get("key") or p.get("codigo")`.
- Cada problema incluye `confianza`: `alta` con 3 o más fuentes y `media` con 2. La aceptación de escombros basada en contenido informado por el vecino usa una fuente y confianza `baja`. El campo superior `predominante` contiene la clave del problema de mayor gravedad. Si hay empate, elige el que tenga más fuentes. Vale `null` cuando no hay uno.
- `verificacion_escombros`, cuando aparece, informa `estado`, `motivo`, `basado_en_contexto` y `requiere_nueva_foto`. Su estado `apto` significa que la ubicación y presentación sirven para el retiro, no que el material esté confirmado. Para decidir qué reclamo se acepta, usá `problemas`. Una contradicción de contenido puede requerir aclaración aunque `requiere_nueva_foto` sea `false`.
- `patente` puede aparecer en escenas de `vehiculo_mal_estacionado` o `vehiculo_abandonado`. Acepta formatos argentinos como `AB123CD` y `ABC123`. Cada recorte necesita dos lecturas iguales y ninguna válida distinta. Si la misma foto confirma ambas incidencias, los lectores ven también la escena con la chapa marcada y deben coincidir en que pertenece al vehículo protagonista. Para comparar las patentes, la API revisa todos los recortes que alcanzan el ancho mínimo y publica la chapa en las dos cuando sólo corrobora una patente. Completo (prueba) usa los mismos lectores de recortes que `/vehiculo`. Si hay varios recortes, la patente queda vacía cuando falta presupuesto para revisar alguno o falla una consulta. Los demás modos también pueden releer la foto entera para una sola incidencia si el detector no está disponible.
- `bolsas` aparece solo en un `retiro_escombros` confirmado. Acepta valores de 1 a 15 y `null`. Completo (prueba) también devuelve `0` cuando dos lecturas coinciden en que sólo hay material suelto. `verificacion_escombros` informa `bolsas_minimo` y `bolsas_recuento_completo`. Si el total queda abierto, se informa el mínimo visible y `bolsas` queda en `null`. En Completo (prueba), si la revisión de carga separa los sacos de obra de otros residuos y cuenta menos sacos que el mínimo anterior, se informa el mínimo de esa pila con una sola fuente. La cantidad exacta queda sin confirmar. En Completo (prueba), un total mayor a 15 se conserva en el resumen y `bolsas` queda en `null`. En Completo, cuando falta un mínimo corroborado en alcance, se conserva el recuento de los lectores que votaron escombros y el desempate del árbitro. En `posibles` y `descartados_por_foto` no viaja.
- `retiro_muebles` abarca muebles, electrodomésticos, tapas de telgopor y otros objetos voluminosos descartados. Los elementos instalados o en uso quedan fuera del retiro. Escombros y poda tienen sus propios servicios.
- `objeto_tipo`, `objeto_tam` y `objeto_cant` aparecen solo en un `retiro_muebles` confirmado. `objeto_tipo` es el objeto dominante con uno de estos rótulos: `heladera`, `lavarropas`, `cocina`, `televisor`, `electronica`, `colchon`, `somier`, `sillon`, `silla`, `mesa`, `placard`, `estanteria`, `puertas`, `ventanas`, `maderas`, `cajas`, `alfombra`, `sanitario`, `vidrios`, `chatarra`, `bidones` u `otros` (mezcla o nada que encaje); un rótulo fuera de la lista no cuenta. `objeto_tam` es `chico` si una persona lo carga sola o `grande` si hacen falta más de una (una carga mixta es `grande`). `objeto_cant` cuenta ítems, no pilas: entero de 1 a 15 o `null` si no se pudo contar. En Completo, los tres se resuelven como `bolsas`: la lectura más repetida entre los lectores que votaron la categoría, el empate lo decide el árbitro en su misma llamada y sin árbitro queda `null`. Completo (prueba) publica el recuento de su lectura final cuando puede contar las piezas.
- `objetos` aparece solo en un `retiro_muebles` confirmado: lista de hasta 8 nombres cortos de los objetos voluminosos que se ven, en texto plano y uno por ítem (`["heladera", "colchón", "dos puertas"]`), para armar el detalle de un formulario sin recortar `descripcion`. Sale de la misma respuesta JSON de cada lector, sin llamadas extra, y se publica aunque haya un solo lector activo. Se unen las listas de los lectores que votaron la categoría, sin repetir, primero lo que más lectores nombraron. Sólo nombres de objetos: se descartan lugares, personas, nombres propios y cualquier ítem que esté en el `contexto` del vecino y que ningún lector mencione por su cuenta. Vacía (`[]`) si ningún lector nombró nada.
- `foto_valida` dice si la imagen respalda el contexto. `true` significa que sirve como prueba, `false` que no muestra lo reclamado y `null` que no pudo evaluarse. Un valor `null` no significa que la foto sea correcta.
- `foto_valida_estado` explica ese resultado. `corresponde` y `no_corresponde` acompañan a `true` y `false`. Con `null` puede valer `sin_contexto`, `empate`, `sin_opinion` o `no_evaluado`. Solo `no_corresponde` descarta los hallazgos visuales.
- `posibles` reúne detecciones no confirmadas y siempre está presente. `origen` puede ser `foto`, `foto_no_relacionada` o `contexto_vecinal`.
- `descartados_por_foto` contiene lo que mostraba una imagen marcada con `foto_valida: false`. Esas entradas no se reportan y traen `motivo_descarte`.
- `descripcion` resume la escena. La escribe el árbitro cuando interviene; de lo contrario se usa la descripción del verificador que más coincide con el resultado. Sin verificación vale `null`.
- `categorias_contexto` contiene lo que describe el texto y la foto no confirma. No modifica `gravedad_maxima` ni `hay_problema`, pero sí puede hacer que `hay_reclamo` sea `true`. Cada entrada trae `respaldo_visual`, con valor `compatible`, `neutral` o `contradice`. Un reclamo ajeno a las 46 categorías puede mapear a una prestación de [`prestaciones.json`](prestaciones.json), que usa `codigo` en lugar de `key`.
- En Completo (prueba), si sólo falla la revisión de una rama, el análisis queda parcial. Un pedido independiente de poda, arbolado u obstrucción conserva los servicios confirmados, por ejemplo retirar un colchón y reparar la vereda.
- `elementos_detectados` enumera los contenedores visibles aunque no tengan problemas.
- `en_duda` contiene categorías con una fuente que el árbitro no resolvió. Las detecciones aisladas normalmente aparecen en `posibles`. La excepción son las claves de presencia `contenedor_*`: no pasan por el árbitro ni por `posibles`. Con una fuente quedan en `en_duda`; con dos pasan a `elementos_detectados`.
- `calidad_foto` informa `lado_menor`, `nitidez`, `luminancia` y `definicion`, que puede ser `buena` o `limitada`. No filtra resultados ni cambia decisiones. Sobre 200 fotos etiquetadas por personas, la calidad global no predijo los errores.
- `modelos` contiene la salida de cada modelo de visión. El clasificador local no aparece ahí.
- `modelo_local`, cuando se ejecutó, contiene `probabilidades` con clave, nombre y `score`, además de `umbral` y `revision_material`. El nombre histórico del campo no implica probabilidades calibradas: son puntuaciones del clasificador, separadas del veredicto. La interfaz las muestra en "Más detalle". No se publican el contexto ni los demás datos internos.

### Respuestas de revisión de materiales

Cuando se ejecuta `alcance_escombros`, `verificacion_escombros` incluye el
diagnóstico con `detalle_version: 1`. Está disponible en `/clasificar` y en
los resultados de `/trabajos`, también al recuperar un análisis de caché.
No agrega consultas a los modelos ni cambia el veredicto.

| Campo | Contenido |
| --- | --- |
| `detalle_estado` | `completo` si todos los participantes respondieron válidamente; `parcial` si algunos fallaron; `sin_respuestas` si todos fallaron; `no_disponible` si faltan datos verificables de un resultado histórico. |
| `revisiones` | Una entrada por modelo participante, en el orden configurado durante ese análisis. Los reintentos no son fuentes adicionales. |
| `decision` | Etapa, reglas aplicadas, explicación determinística y movimientos de categorías. Puede ser `null` en resultados históricos. |

Un diagnóstico `completo` puede tener opiniones contradictorias y
`requiere_revision: true`. Tampoco garantiza que haya suficientes fuentes
para confirmar: describe las respuestas obtenidas, no su certeza.

Cada revisor incluye `modelo`, `estado` (`ok` o `sin_respuesta_valida`),
`respuesta` y `ajustes`. `respuesta` contiene los valores efectivos de
`ubicacion`, `presentacion`, `material`, `hay_bolsas_opacas_o_parciales`,
`afirmacion_vecinal`, `afirma_validada`, `residuos_comunes_independientes` y
`otros_retiros_independientes`, junto con `evidencia_ubicacion`,
`evidencia_presentacion` y `evidencia_material`.

Las evidencias son observaciones del modelo, no hechos confirmados. Se
limitan a 160 caracteres y pueden ser `null` por saneamiento. Eso no
convierte una respuesta válida en fallida. No se publican citas del vecino,
prompts, respuestas crudas, errores del proveedor ni el contexto. Si el pedido
contiene contexto vecinal, las tres evidencias de texto son `null`: no se
puede garantizar que una frase libre no copie o parafrasee un dato del vecino.
Los valores estructurados y los ajustes siguen disponibles. Cuando
falla un revisor, `respuesta` es `null` y `ajustes` es `[]`.

Los ajustes distinguen el valor original del valor aplicado. Por ejemplo,
un modelo puede responder `incompatible_visible` y también indicar bolsas
opacas; el voto efectivo pasa a `oculto_o_ambiguo`. El registro conserva
`campo`, `valor_original`, `valor_aplicado` y uno de estos códigos en `motivo`:

- `presentacion_incompatible_con_bolsas_opacas`.
- `material_incompatible_sin_descartar_bolsas_opacas`.

`decision.reglas` enumera las ramas aplicadas. El catálogo es
`conservar_basura_publica`, `material_contradictorio`, `alcance_excluido`,
`alcance_indeterminado`, `contexto_sin_respaldo`, `escombros_por_contexto`,
`retirar_servicios_sin_residuos_independientes`, `material_publico_disputado`
y `sin_cambios`. Este último aparece solo si no se aplicó otra regla. Una
regla puede haberse aplicado sin mover categorías, por ejemplo al conservar
una recolección que ya estaba confirmada; por eso `efectos` puede ser `[]`.

Cada entrada de `decision.efectos` contiene una `key`, sus ubicaciones
`antes` y `despues` de esa etapa, y las `reglas` que explican el movimiento.
Las ubicaciones posibles son `problemas`, `posibles`, `categorias_contexto`,
`descartados_por_foto`, `elementos_detectados` y `en_duda`. Las listas vacías
indican ausencia pública. Los hallazgos exclusivos del local se filtran
antes de comparar; no se exponen a través de `antes`.

Ejemplo sintético de un efecto dentro de una decisión de conflicto:

```json
{
  "key": "recoleccion",
  "antes": ["problemas"],
  "despues": ["posibles", "en_duda"],
  "reglas": [
    "retirar_servicios_sin_residuos_independientes",
    "material_publico_disputado"
  ]
}
```

`despues` describe el cierre de `alcance_escombros`. Una etapa posterior
puede cambiar la categoría; para consumir la clasificación usá siempre
las colecciones finales del resultado. El diagnóstico no atribuye a esta
revisión decisiones previas del local o del árbitro.

Un identificador de modelo que contiene una URL o parece una credencial se
omite y el detalle se marca `no_disponible`.

Un resultado histórico conserva únicamente las respuestas identificables,
con `ajustes: null` si no se guardaron las normalizaciones. Sus evidencias
de texto se omiten si no se puede verificar el saneamiento del contexto.
Si solo quedó el JSON público anterior, el diagnóstico es:

```json
{
  "detalle_version": 1,
  "detalle_estado": "no_disponible",
  "revisiones": [],
  "decision": null
}
```

No se vuelve a analizar la foto para completar ese detalle. Si la etapa
no se ejecutó, se conserva la ausencia de `verificacion_escombros`.
`tokens_api`, `tokens_api_completos` y `costo_api` siguen describiendo el
análisis original; esta lista de revisores no desglosa todas sus llamadas.

### Conclusión publicada

`conclusion` resume lo publicado sin cambiar `problemas` ni las invariantes:
`estado` es `confirmada` (hay problemas), `por_texto` (solo `categorias_contexto`),
`rechazada` (foto rechazada por ámbito o calidad), `preliminar` o `sin_indicios`;
`categorias` lista `key` y `nombre`; `texto` es la frase que muestra la tarjeta.

`preliminar` solo aparece en un modo sin árbitro (Económico) cuando no hay
problemas confirmados y quedan `posibles` de origen foto sin veredicto. Ahí
`requiere_revision` vale `true`, la descripción pasa a "Lectura preliminar: se
detectaron indicios de ... Requieren corroboración." y la tarjeta titula
"Lectura preliminar: requiere corroboración". `hay_problema` sigue en `false`:
un voto único no confirma nada; describe lo que vio el lector para que una
persona o un análisis en Completo lo corrobore. En Equilibrado y Completo los
`posibles` ya pasaron por el árbitro y la conclusión es `confirmada` o
`sin_indicios`. El CSV exporta `conclusion_estado`.

### Consumo de tokens por foto

La respuesta de análisis incluye `tokens_api`, la suma de `usage.total_tokens`
informada por OpenRouter en todos los intentos usados para procesar esa foto.
Incluye verificadores, árbitro, revisiones dirigidas y el especialista de
contenedores. Si falta el total y están ambos conteos, suma `prompt_tokens` y
`completion_tokens`. Los detalles de razonamiento y caché no se suman otra vez.

`tokens_api_completos` indica si todos los intentos informaron un conteo válido.
Si vale `false`, `tokens_api` contiene solamente la suma conocida: el consumo de
los intentos sin datos no se puede determinar. Sin llamadas, el total es cero y
el conteo está completo. Cada foto tiene su propio acumulador, incluso cuando
se procesan varias en paralelo.

`tokens_entrada` y `tokens_salida` suman por separado `prompt_tokens` y
`completion_tokens` de los mismos intentos (la salida incluye el razonamiento).
`tokens_desglose_completo` vale `false` si algún intento informó el total pero
no esos dos conteos; en ese caso las sumas parciales se conservan sin inventar
la diferencia.

Una respuesta recuperada de la caché local conserva los tokens del análisis
original; ese valor no representa consumo adicional por consultar la caché.
Estos campos no generan llamadas extra ni modifican las clasificaciones o el
campo `costo_api`. La tarjeta de la página muestra el costo, los tokens con su
desglose y el costo por millón de tokens (`costo_api` dividido por `tokens_api`)
cuando el análisis tuvo costo; el CSV exporta las mismas columnas.

### Respuestas completas del proveedor

Los verificadores y el árbitro usan únicamente `message.content` con
`finish_reason=stop`. No usan el razonamiento interno como respuesta final.
Una terminación ausente, desconocida o interrumpida, una negativa del proveedor
o un mensaje sin contenido JSON utilizable dejan la etapa como fallida. Si la
terminación nativa declara un límite, interrupción o uso de herramientas,
tampoco se acepta aunque el estado normalizado diga `stop`. Otros nombres
nativos pueden variar según el proveedor; se conserva el estado normalizado.

Una respuesta HTTP que llega pero no se puede usar no dispara otro envío automático.
Su costo y sus tokens conocidos se contabilizan una sola vez. Si el cuerpo no
se puede decodificar, el conteo de tokens queda incompleto; no se inventa el
consumo faltante. Los errores de transporte mantienen su política de reintentos. Un error informado en el
cuerpo de una respuesta HTTP también detiene ese intento; no se supone que estuvo
libre de cargos. La evaluación con respuestas guardadas aplica la misma
validación y conserva una caché vigente marcada como reutilizable que resulte
incompatible, sin reenviarla. El vencimiento y la opción explícita `--fresh`
mantienen su comportamiento anterior de solicitar una respuesta nueva.
El evaluador informa `cache_rejected`, con la ruta y el motivo del rechazo,
y lo registra en su historial de solicitudes. En la API, los fallos se
reflejan en `analisis_estado` y `analisis_limitaciones`; no equivalen a que la
foto esté libre de problemas.

### Inventario especializado de contenedores

`CONTENEDORES_ESPECIALISTA=1` y `MODELO_CONTENEDORES` activan una pasada para identificar secos,
húmedos de carga lateral y húmedos de carga bilateral. Usa la misma foto
original, seis referencias privadas y la configuración validada. La plantilla
se instala fuera de git en `eval/vision/private/serving-contenedores-051.json`;
el módulo verifica su SHA-256 antes de cada solicitud. Sin la bandera, el
comportamiento anterior se conserva. Las cuotas y la opción de desactivar la
verificación siguen aplicando.

La respuesta pública agrega `contenedores`: `estado` es `confirmado` o
`revision`; `tipos` es una lista (vacía si no se detectan contenedores) o `null`
cuando hace falta revisión; `motivo` explica la revisión. Los tipos confirmados
sustituyen solamente esos tres tipos en `elementos_detectados`. Recolección,
escombros, daños y los otros reclamos conservan sus reglas. Si una lectura vacía
contradice un reclamo confirmado sobre un contenedor, el inventario público
queda en revisión. La presencia visible sigue siendo informativa cuando la foto
no corresponde al texto del reclamo.

El campo `contenedores.observaciones_tipos` solo aparece cuando el inventario
queda en revisión. Conserva los tipos observados por modelos identificados con
`ok: true`, con `key`, `fuentes` y `estado: "pendiente_de_inventario"`. `fuentes` cuenta modelos
distintos, no contenedores ni intentos. Las lecturas anuladas no se incluyen.
Estas observaciones no confirman tipos ni pasan a `elementos_detectados`.
La lista puede estar incompleta; una lista vacía tampoco demuestra ausencia.
La ausencia comprobada se expresa con `estado: "confirmado"` y `tipos: []`.

La página muestra las observaciones como pendientes, junto al aviso de revisión,
y conserva los reclamos respaldados de daño, desborde o vaciado. El detalle
reutiliza las lecturas existentes y no agrega llamadas ni consumo. Los modos
sin especialista mantienen su contrato y no agregan este inventario.

Los fallos de transporte no se guardan en caché. En modo Completo, una duda visual
válida del especialista puede activar una comprobación de presencia con los mismos
tres verificadores configurados. Cada uno recibe la foto sin inventario ni votos
previos. Solo tres ausencias explícitas, con evidencia y modelos distintos,
permiten publicar `tipos=[]`. Una presencia, una duda (`presente=null`), una
respuesta inválida o una falla mantienen la revisión. Las lecturas no proponen
tipos ni reemplazan inventarios ya confirmados. Económico y Equilibrado no
ejecutan esta etapa. La interfaz muestra ese estado y el CSV agrega
`contenedores_estado` y `contenedores_motivo`.

Cuando se corrobora ausencia, `contenedores.revision_presencia` conserva
`motivo_previo` y las tres `lecturas`, con `modelo`, `presente` y `evidencia`.
El campo principal `contenedores.estado` sigue siendo la decisión final: un
reclamo confirmado sobre un contenedor puede mantenerlo en revisión aunque esas
lecturas informen ausencia. La interfaz y el CSV conservan ese estado.

El especialista y la comprobación opcional comparten un plazo de 40 segundos.
Cada lector adicional hace un solo intento y los tres se consultan en paralelo;
una foto incierta puede sumar hasta tres solicitudes. Si quedan menos de cinco
segundos, no se inician esos pedidos. La revisión por falta de tiempo o por un
fallo de esta etapa no se guarda en caché. Todas las llamadas suman costos y
tokens, incluidos intentos fallidos con el consumo conocido. Un fallo original
del especialista no activa nuevos envíos. La API conserva `costo_api`, pero la
página no muestra importes. El promedio anterior, sin esta comprobación
opcional, fue USD 0,0038 adicionales por foto en 100 fotos; no representa el
costo de las otras categorías. Tras la revisión humana de cuatro referencias,
hubo 98 respuestas automáticas correctas, un tipo omitido y una revisión. Ese
resultado no garantiza la exactitud en otras fotos ni evalúa el conteo de
contenedores.

### Evaluación de la foto y observaciones de higiene

La API separa la correspondencia con el comentario (`foto_valida`) de la posibilidad de aceptar la imagen. Una foto puede corresponder al objeto mencionado y, aun así, no servir para un reclamo por estar dentro de una vivienda.

- `evaluacion_foto.rechazada`: rechazo por interior o calidad insuficiente corroborada. En ese caso no hay servicios confirmados, posibles ni elementos detectados. La respuesta conserva el consumo y el estado del análisis.
- `evaluacion_foto.requiere_revision`: devuelve `true` cuando el estado es `senal_negativa_no_corroborada` o `calidad_contradictoria`. También se activa en `indeterminada` si una lectura válida informa ámbito `mixto` o `indeterminado`; la indicación pide aclarar la ubicación mediante contexto o una foto, sin afirmar que sea interior. Conserva los hallazgos. Si hay un rechazo o un encuadre insuficiente corroborado, prevalece ese estado. La falta de evaluación, por sí sola, no activa esta bandera ni demuestra que la foto sea válida. La `indicacion` puede ser una nota para quien revisa; para exigir otra foto, usá `requiere_nueva_foto` o `requiere_foto_complementaria`, que no se activan por una duda de ámbito.
  En ese caso, aportar contexto y adjuntar una foto son alternativas para aclarar la ubicación; la API no exige ambas ni impone una nueva foto.
- `contexto_visual.suficiente`: `true`, `false` o `null`. Lo decide una pregunta separada de encuadre a cada lector (`prompts/dirigidos/encuadre_higiene.txt`, #114), después de la primera pasada, con el criterio de uso de la cuadrilla de Higiene: para material retirable (residuos, escombros, poda, muebles, bolsas) la foto tiene que permitir localizar y estimar la intervención con una extensión representativa y un plano de apoyo visible para reconocer el lugar y comprobar después que se resolvió; para un objeto fijo dañado (contenedor, cesto, buzón eléctrico, vereda, cordón) alcanza ver el objeto y el daño, aunque sea un primer plano. Corre en Equilibrado y Completo (una llamada corta por lector; en Económico no hay mayoría posible y no se paga; `PREGUNTA_ENCUADRE=0` la apaga). Una toma demasiado cerrada puede necesitar una foto complementaria aunque permita reconocer un daño. No borra hallazgos visibles ni demuestra que la escena sea interior. `contexto_visual.estado` distingue `evaluado` de `indeterminado` y `no_evaluado`; con `false`, `motivos` trae códigos estables (`encuadre_demasiado_cerrado`, `entorno_no_visible`, `situacion_cortada`, `demasiado_lejos_o_borrosa`) e `indicacion` dice qué mostrar en la nueva foto (más abierta, o más cerca y enfocada cuando el único motivo es `demasiado_lejos_o_borrosa`).
- `evaluacion_foto.calidad_suficiente`: `true`, `false` o `null`, con `estado_calidad` y `motivos` (`desenfoque`, `movimiento`, `oscuridad`, `sobreexposicion`, `detalle_insuficiente`). Un `false` corroborado rechaza la foto y pide otra; un fallo técnico o una evaluación sin acuerdo deja `null`, nunca un rechazo.
- Cómo se decide: el ámbito exige que todos los lectores coincidan. La calidad y el encuadre se deciden por mayoría de lectores distintos: en Completo, dos votos iguales alcanzan aunque el tercero opine lo contrario; en Equilibrado hacen falta los dos; Económico no evalúa estos campos. Un lector que falló no cuenta a favor ni en contra y un `false` sin motivo no es un voto. Cada entrada de `modelos` publica la lectura `evaluacion_foto` de ese lector para auditar la decisión.
- `problema_principal`: selecciona una categoría ya confirmada. Con varios problemas, Completo busca acuerdo entre los lectores. Si no coinciden, Completo compara esas categorías finales sin sumar un cuarto verificador ni cambiar la clasificación. Económico y Equilibrado no hacen esa llamada. Si la comparación falla o no identifica una categoría confirmada, el campo queda indeterminado o sin evaluar. Los demás problemas permanecen en la respuesta.
  Si Completo (prueba) termina el análisis y solo confirma escombros y recolección, puede elegir el grupo que predomina por su volumen y ubicación en la foto. Si al revisar la carga no se distingue cuál predomina, los dos retiros quedan sin un problema principal.
- `observaciones_higiene.materiales`: observaciones de material, ubicación y presentación, con estado de corroboración. La cantidad es relativa; no estima kilos ni metros cúbicos. El material no determina por sí solo el servicio.
  La interfaz muestra ese detalle en "Materiales informados", con cantidad relativa,
  estado y número de fuentes. Una lista vacía no prueba ausencia de residuos. En
  fotos rechazadas no se muestra esta sección.
  Si una lectura usa la ubicación general `vereda`, sus materiales se conservan
  con `ubicacion=indeterminada`, sin atribuirlos al frente de un inmueble.
  `normalizacion_parcial=true` identifica esa recuperación. Todos los materiales
  de ese resultado quedan pendientes de corroboración y con cantidad indeterminada;
  la interfaz explica que faltan ubicaciones precisas. Esa lectura parcial no entra
  en el consenso de bolsones ni de orientación de limpieza. Los demás errores de
  formato no se corrigen por suposición. El cambio no agrega consultas a modelos.
  El estado general `parcial` describe los materiales disponibles; bolsones y
  orientación conservan sus propios estados y pueden seguir en `no_evaluado`.
  La agrupación actual usa material, ubicación y presentación; no identifica un
  objeto único ni distingue dos focos que compartan esos atributos.
  Si una lectura incluye `materiales_contexto`, esos materiales se publican aparte
  con `estado=aportado_por_texto` y no entran al resumen visual de ese lector.
  Un material citado en el comentario y también listado como visible en la misma
  lectura se conserva solo como texto: la cita no demuestra el contenido de una
  bolsa opaca. Sin esa clave, `origen` sigue en `no_evaluado`; no se infiere el
  origen a partir del número de fuentes. Identificar cada foco sigue pendiente
  en #56.
  `detalle_materiales` conserva las descripciones individuales que devolvieron los
  modelos, disponibles en "Qué describió cada modelo". Cada lectura incluye modelo,
  material, ubicación, presentación, cantidad y evidencia, con `estado=lectura_individual`
  y `origen` `visual`, `texto` o `no_evaluado`. Su `referencia` identifica una fila dentro de esta respuesta;
  no es un identificador de objeto ni se mantiene entre reanálisis. Dos descripciones
  del mismo material se conservan aunque el resumen las agrupe. La evidencia usa
  el saneado de texto de la API y se limita a 500 caracteres;
  `evidencia_truncada` indica el recorte. `normalizacion_parcial`
  mantiene la limitación de ubicación de la lectura. El detalle tiene estado
  `disponible`, `no_evaluado` si no hay descripciones conservadas (también en respuestas
  anteriores), o `no_aplica` con lista vacía si la foto fue rechazada. Estas lecturas
  no suman votos ni cambian servicios, bolsones u orientación; tampoco agregan consultas.
- `observaciones_higiene.bolsones`: distingue presencia (`true`, `false`, `null`) de exclusión del retiro por presentación. No pide otra foto únicamente porque el material esté en un bolsón excluido.

- `observaciones_higiene.orientacion_limpieza`: orientación informativa, sin anular recolección, otros retiros ni reclamos independientes. La limpieza cotidiana de la vereda requiere un encuadre claro frente a un inmueble. Las hojas caídas en esa vereda bastan para ofrecer esta orientación, aunque los lectores no acuerden si están acumuladas o dispersas, aunque la cantidad sea abundante, y aunque no marquen el indicador interno de limpieza cotidiana. Un rechazo explícito de esa limpieza deja indeterminada la escena de solo suciedad cotidiana. Si las hojas en esa vereda están corroboradas, papel, plástico o polvo dispersos sobre la misma vereda no apagan esa orientación, aunque no estén aislados, no acuerden cantidad o algún lector marque el rechazo. Si esos livianos están en cantidad significativa, la orientación queda indeterminada. Un envoltorio liviano sin hojas sigue pidiendo presentación dispersa, cantidad aislada y acuerdo. Bolsas, acumulaciones de basura, poda cortada, muebles y materiales de obra quedan fuera de esa orientación. Las hojas caídas naturalmente no se convierten en residuos domiciliarios por su cantidad.
  El estado es `no_evaluado` cuando no quedó ninguna lectura de observaciones disponible (incluidos errores o verificación desactivada); `indeterminada` cuando hay lecturas pero no alcanzan para dar orientación; `orientacion_disponible` cuando se cumplen las condiciones; y `no_aplica` cuando la foto fue rechazada. Una lectura válida sin materiales sigue siendo una evaluación, no prueba ausencia de suciedad ni se convierte en `no_evaluado`. Una sola fuente o fuentes duplicadas no producen acuerdo.
  Todos los estados incluyen `es_informativa=true` e identifican `jurisdiccion=CABA`, `politica=limpieza_veredas_y_deyecciones_caba`, `version_politica` y `fuentes_consultadas_el`. La versión identifica la regla del sistema, no la fecha de vigencia de una norma. La fecha de consulta se actualiza al volver a comprobar las fuentes; no es la fecha de análisis de cada foto. `fuente`, `tarea`, `responsable_orientativo` e `indicacion` solo se agregan cuando hay orientación disponible. Las revisiones de alcance de escombros pueden informar un bolsón, pero no reemplazan las lecturas de orientación de limpieza. Las fuentes consultadas el 13/09/2026 son la [guía de limpieza de veredas de CABA](https://buenosaires.gob.ar/gcaba_historico/noticias/buenos-aires-limpia-todo-lo-que-necesitas-saber-para-cuidar-tu-barrio) y el [artículo 29 inciso c de la Ordenanza 41.831](https://boletinoficialpdf.buenosaires.gob.ar/util/imagen.php?idf=1&idn=30564), para deyecciones de animales.

En `bolsones`, `estado` diferencia `corroborado`, `contradictorio`,
`indeterminado`, `no_evaluado` y `no_aplica`. La falta de evaluación no equivale
a ausencia. El campo `retiro_caba` conserva su contrato: una presencia
corroborada no basta para excluir un servicio.

Cuando el alcance ya excluyó el retiro por presentación, el resumen informa
`jurisdiccion: "CABA"`, `politica: "bolsones_obra_caba"`,
`servicio: "retiro_escombros"`, `motivo: "presentacion_no_admitida"`,
`accion: "consultar_servicio"` y una `indicacion` para consultar al 147.
Sin esa exclusión, servicio, motivo, acción e indicación son `null`.
Jurisdicción y política identifican la configuración aplicada incluso cuando
el retiro queda sin evaluar; no representan un hallazgo de material.
La política identifica el criterio operativo existente del proyecto; no
determina el material o peso ni se aplica como regla nacional.

La [información municipal de recolección programada](https://buenosaires.gob.ar/gcaba_historico/jefatura-de-gabinete/higiene/recoleccion-programada),
consultada el 13/09/2026, indica el 147 como canal del servicio. Describe
condiciones de retiro, pero no expresa una prohibición universal de bolsones.
La orientación no prescribe fraccionar o trasladar material a partir de una foto.

La interfaz distingue la presentación no admitida de una foto insuficiente y
conserva los otros problemas confirmados. `requiere_cambio_presentacion` no
anula una solicitud de foto por calidad o contexto: en esos casos
`verificacion_escombros.requiere_nueva_foto` sigue en `true`.

La guía del Gobierno de la Ciudad indica barrer desde el cordón hacia el frente, juntar los residuos y embolsarlos. No indica barrerlos a la calzada. Las deyecciones de animales tienen una obligación de recolección para quien lleva al animal; una foto no identifica a esa persona. Las fuentes de estas orientaciones se incluyen en el objeto de respuesta cuando corresponde:

- https://buenosaires.gob.ar/gcaba_historico/noticias/buenos-aires-limpia-todo-lo-que-necesitas-saber-para-cuidar-tu-barrio
- https://boletinoficialpdf.buenosaires.gob.ar/util/imagen.php?idf=1&idn=30564

Un valor `null` o un estado indeterminado no significa ausencia. Las evaluaciones incompletas tampoco cuentan como acuerdo. Si hay evidencia corroborada de un problema y a la vez los lectores dicen que la calidad impide evaluarlo, se conserva el problema y se publica `calidad_contradictoria` para revisión.

### Cambios de contrato

`version` sube cuando cambia lo que publica la API. Un cliente que lee `version` puede saber qué campos esperar.

| Versión | Fecha | Cambio |
| --- | --- | --- |
| 13 | 2026-12-22 | Endpoints nuevos `POST /vehiculo/lote` (`foto_1` a `foto_8` y `contexto`: un juego de fotos por vehículo, con los demás desenfocados) y `POST /vehiculo/sello` (`foto_1` a `foto_8` y `texto`: franja con dirección, fecha y hora). |
| 12 | 2026-11-26 | Todas las salidas de voluminosos descartados usan `retiro_muebles`. Se retiran la clave anterior y su campo `elemento` de los análisis nuevos (#344). |
| 10 | 2026-10-16 | Endpoint nuevo `POST /comparar` (`file_a`, `file_b`): `misma` (`si`, `no`, `duda`) y `motivo`, con las lecturas en `modelos` y `arbitro`. |
| 11 | 2026-11-01 | Endpoint nuevo `POST /vehiculo` (`file`, `file_b` opcional, `contexto`): chapas por foto con `patente`, `legible`, `motivo` y lecturas, `patente` del conjunto y `escena` por consenso (#215, #216). |
| 9 | 2026-10-16 | `retiro_objetos` deja de plegarse a `retiro_muebles` y es categoría propia (47 en total) con `problemas[].elemento` (`cemento`, `canos`, `bolardos`, `bancos`, `relojes`, `carteles` o `null`). El nombre de `retiro_muebles` pasa a "Retiro de residuos voluminosos (muebles y electrodomésticos)". |
| 8 | 2026-10-16 | `problemas[].objetos` en `retiro_muebles` confirmado: lista de hasta 8 objetos voluminosos vistos. |
| 7 | 2026-10-16 | `problemas[].objeto_tipo`, `objeto_tam` y `objeto_cant` en `retiro_muebles` confirmado: objeto dominante (rótulo cerrado), tamaño y cantidad. |
| 6 | 2026-10-16 | `problemas[].bolsas` en `retiro_escombros` confirmado: cantidad de bolsas de escombros (1 a 15 o `null`). |
| 5 | 2026-10-16 | `contexto` acepta hasta 2000 caracteres en `/clasificar` y `/trabajos` (antes 500). El exceso se recorta. |
| 4 | 2026-08-06 | El voto del modelo local no se publica: `fuentes` es un conteo y las detecciones sostenidas solo por el clasificador local se filtran. |

## Varios vehículos en las mismas fotos

### `POST /vehiculo/lote`

Recibe `multipart/form-data` con `foto_1` a `foto_8`, `contexto` y `modo`. Cada foto lleva su propio nombre de campo. Separa cada vehículo por su silueta, lee las chapas y le pide a dos lectores que miren todas las fotos juntas, con los vehículos numerados, para decir cuáles son el mismo. Los lectores salen de `LECTORES_LOTE`; sin esa variable son los dos primeros de `VERIFICADORES`.

Devuelve `vehiculos`: uno por patente corroborada y uno, con `patente: null`, por cada vehículo denunciado cuya chapa nadie pudo leer. Cada uno trae `patente`, `tipo`, `color`, `reportado`, `infracciones`, `contenedor`, `personas_visibles`, `conductor_adentro` y `fotos`. Cada foto trae `foto` (índice del envío), `imagen` (JPEG en base64, con los demás vehículos y chapas desenfocados), `chapa_visible` y `recorte_chapa`. `dudoso` avisa que una foto se atribuyó con un solo lector.

`cordon_amarillo` sigue el artículo 2.4.4.1 del Código de Tránsito y Transporte de la Ciudad: el cordón amarillo prohíbe estacionar las 24 horas, y el 7.1.21 aplica las mismas normas a las motos. `contenedor` estima la distancia al contenedor de residuos. La Ciudad recomienda dejar un metro por delante y por detrás; es una recomendación y no una infracción, por eso va en un campo aparte.

La respuesta no se guarda en caché. El separador es Mask R-CNN de torchvision en CPU: descarga unos 170 MB la primera vez y usa unos 500 MB de memoria mientras trabaja.

### `POST /vehiculo/sello`

Recibe `foto_1` a `foto_8` y `texto` (hasta tres líneas) y devuelve `imagenes`, cada una con una franja debajo. No consulta modelos ni tapa parte de la foto.

## Reglas de clasificación

### Hallazgos y servicios propuestos

`problemas` conserva los hallazgos confirmados. `solicitudes_sugeridas` propone
los servicios que conviene revisar y tiene siempre `requiere_confirmacion: true`.
No presenta una solicitud municipal ni guarda una aprobación humana.

La propuesta distingue `propuesta`, `requiere_seleccion`, `requiere_contexto`,
`sin_confirmados` y `no_aplica`. Incluye `servicios`, `candidatos` y `motivo`.
Una escena con varios materiales puede proponer varios retiros. Una tapa de
servicio público confirmada tiene su servicio específico; no exige agregar
reparación de vereda. Los otros hallazgos siguen disponibles aunque no integren
los servicios propuestos.

En Completo, las preguntas de encuadre y de aptitud se ejecutan por separado.
La de aptitud comprueba calidad y ámbito con evidencia; su respuesta de encuadre
no reemplaza la pregunta específica. Las lecturas faltantes quedan registradas
como fallas y no se convierten en votos favorables. Si falta encuadre y tampoco
hay acuerdo sobre la vía pública, los retiros quedan como posibles. El detalle
visible se conserva cuando la ubicación pública sí está corroborada.

La revisión de omisiones busca envases de pintura, tanques descartados y venta
ambulante con una vista completa y recortes de la misma foto. Necesita al menos
dos fuentes distintas que identifiquen el mismo tipo y uso. Una pertenencia en
uso explícita bloquea el retiro de ese tipo. Esta etapa conserva los hallazgos
anteriores y deja su evidencia en `revision_omisiones`; no reescribe los votos
iniciales. Si la revisión de alcance excluyó un bolsón de obra con al menos dos
lectores distintos y no corroboró basura independiente, esta etapa no vuelve a
consultar residuos ni agrega recolección por su contenido. Los hallazgos de otros
objetos y la basura independiente corroborada conservan su recorrido.
Un elemento con formato inválido no acredita ausencia. Recibe también
el testimonio del vecino como dato no verificado para distinguir descarte de
venta. Los objetos alineados o los estuches abiertos no prueban comercio; hace
falta evidencia de un puesto en el espacio público. Los afiches ya desprendidos
y descartados como papel corresponden a recolección, no a retiro de afiches
todavía pegados o colgados.

La comprobación de cubiertas usa referencias privadas con una huella fija.
Una lectura de tapa montada o articulada impide confirmar una ausencia nueva.
El veto previo del daño se conserva. La falta de las referencias se publica como
falla, sin inventar un resultado. Las fotos de referencia son material de
calibración y no cuentan como evaluación independiente.

Antes de publicar una reparación de cordón en Completo, una comprobación
específica compara su geometría con referencias privadas y revisa la vista
completa más tres recortes inferiores. Los tres lectores deben coincidir en
una rotura del cuerpo del cordón. El acuerdo sobre diseño o desgaste descarta
esa reparación; los desacuerdos y fallos la conservan como posible, con revisión.
No agrega reparaciones nuevas ni modifica barrido, recolección o los votos
iniciales. La evidencia y el hallazgo previo quedan en `revision_cordon`.
Económico y Equilibrado no ejecutan esta etapa.

La comprobación de presencia conserva sus negativas, positivas y abstenciones
en `contenedores.revision_presencia`, aunque no logre resolver el inventario.
Una duda sigue siendo una duda: sólo tres negativas explícitas distintas y con
evidencia permiten confirmar que no hay contenedores.
En esa pregunta de Completo, Sonnet 4.6 y GPT-5.6 Sol reemplazan a Mini y Luna.
Sólo intervienen si el especialista dejó una duda; un inventario ya
confirmado no dispara estas llamadas. Las lecturas se conservan con sus nombres
reales y sus consumos.
La revisión del montaje de cubierta usa Sonnet 4.6 en lugar de Mini, junto a
los otros dos lectores. La expresión explícita `sin tapa` activa esa pregunta
específica, igual que `tapa ausente`; un daño del cuerpo o del pedal conserva
su comprobación propia. Un voto de tapa montada o articulada sigue vetando
la confirmación de ausencia.

### Revisión consolidada

`eval/revision_lotes/consolidada/generar.py` actualiza la página de una ronda
privada a partir de su `datos.json`. La opción `--revision` incorpora una
exportación humana como respaldo para un navegador sin datos guardados; no
reemplaza una revisión existente. La huella de cada foto y el conjunto deben
coincidir.

El formulario separa problemas visibles, servicios solicitados y el motivo
por el que no se eligió un principal. Un campo sin revisar sigue pendiente.
Si hay un único servicio propuesto, lo usa como principal en el formulario;
los hallazgos generales y la prioridad original siguen en la respuesta guardada.
Una categoría rechazada por el árbitro no se carga como duda ni como un negativo
humano. Guardar una propuesta sin cambios no se contabiliza como corrección.
`candidatos.json`, si existe, permite comparar una versión nueva. Sólo ofrece
aplicar una propuesta marcada como verificada, mediante una acción explícita;
la revisión y la propuesta anteriores quedan en sus historiales.

El servidor privado debe servir `mapeo.js`, `propuestas.js`, `solicitudes.js`,
`comparacion.js` y `candidatos.json`, además de la página y sus fotos. El generador
no publica fotos, revisiones ni resultados en el repositorio.

### Contexto y foto

| Situación | Resultado |
|---|---|
| Hay contexto y la foto lo respalda | Se reporta lo de la foto. `foto_valida: true` |
| Hay contexto y la foto no lo respalda | Se reporta lo que pidió el vecino. Lo de la foto pasa a `descartados_por_foto`. `foto_valida: false` |
| Hay contexto y no mapea a nada del catálogo | `hay_problema: false`. No se inventa un reporte |
| No hay contexto | Se reporta lo de la foto. `foto_valida: null` |

Cuando el texto es ambiguo, la API elige la categoría genérica. Por ejemplo, "mi cuadra está llena de basura" corresponde a `recoleccion`, no a `retiro_muebles` ni a `retiro_escombros`.

### Detecciones de una sola fuente

Por defecto, el árbitro no confirma lo que vio una sola fuente. Esas detecciones aparecen en `posibles`. En una prueba con cuatro modelos de árbitro, solo 2 de 21 confirmaciones fueron rescates correctos. `ARBITRO_CONFIRMA=1` recupera el comportamiento anterior.

### Presencia de contenedores

Publicar un contenedor que no existe es un error costoso, por lo que la API aplica dos vetos de presencia mediante revisiones dirigidas y decisión por mayoría.

El veto general se aplica cuando los verificadores confirman un contenedor pero el clasificador local da valores mínimos para todas las claves de contenedor. Si la revisión dirigida concluye que no hay ninguno, la presencia baja a `en_duda`. Para esta decisión, un contenedor municipal es ancho, de unos dos metros. Un tacho angosto y vertical no cuenta como tal.

El segundo veto revisa una clave concreta cuando un objeto junto a un contenedor real fue interpretado como otro contenedor. Se aplica a `contenedor_secos` y al bilateral, donde el clasificador local es un detector confiable. No se aplica al lateral porque es el tipo más común y el que el modelo local más omite. Cuando este veto se activa, la descripción pierde solamente las frases referidas al contenedor descartado.

Con `revision_contenedores: "contenedores-preservacion-20260906"`, una discrepancia local fuerte puede abrir una revisión de color: secos al menos `0.99`, ambos húmedos como máximo `0.01` y tres lecturas completas e independientes, de las cuales al menos dos identifican el mismo tipo húmedo y ninguna identifica otro tipo. Omitir el tipo no equivale a negar el contenedor. Para cambiarlo a secos, al menos dos revisores deben describir verde explícitamente, sin votos de ausencia ni errores. Después se comprueba que no haya otro contenedor húmedo físicamente separado. La descripción se ajusta al tipo confirmado y las lecturas originales siguen disponibles en el detalle.

### Fusión de escombros embolsados

Esta fusión solo se activa con la verificación activa. Tiene un nivel confiado, con puntaje interno mayor o igual a `0.95` y puntaje local de recolección menor o igual a `0.2`, y uno de rescate, con valores de `0.70` y `0.1`.

En ambos niveles debe existir otra pila confirmada. Una poda confirmada bloquea la fusión. También la bloquea el rechazo dirigido de un verificador que indique que no son escombros, salvo en el nivel confiado cuando la corroboración viene solamente de `retiro_muebles`.

Los pesos con `revision_material: "escombros-preservacion-20260906"` permiten además una escena mixta cuando escombros y recolección puntúan al menos `0.95`, un clasificador auxiliar de material también alcanza `0.95` y los verificadores ya confirmaron recolección. Se conservan ambos servicios; poda, rechazo dirigido y exclusiones de alcance siguen bloqueando la promoción. Los pesos anteriores no habilitan esta ruta.

El ajuste parte de los pesos originales y conserva sus puntuaciones sobre fotos de referencia, salvo las correcciones revisadas. Cambia los dos cabezales plegados a escombros y los tres tipos de contenedor; conserva el scaler, la gravedad y los demás cabezales. El auxiliar usa todas las etiquetas de `photo_tags`: una etiqueta principal de recolección no excluye una segunda etiqueta de escombros.

Una respuesta que confirma la existencia de un saco de cemento no demuestra basura común aparte. Tampoco se descarta el cartón por aparecer junto a un mueble: dos respuestas abiertas que identifican cartón separado en el piso pueden corroborar la recolección sin duplicar el voluminoso. La descripción final no puede negar escombros confirmados.

Si la fusión se activa y `recoleccion` estaba confirmada con un puntaje local bajo, esa entrada pasa a `posibles`.

Las variables relacionadas son `FUSION_ESCOMBROS`, `FUSION_ESCOMBROS_UMBRAL`, `FUSION_ESCOMBROS_RECO_BAJA`, `FUSION_ESCOMBROS_UMBRAL_RESCATE` y `FUSION_ESCOMBROS_RECO_RESCATE`.

## Trabajos asíncronos

### `POST /trabajos` y `GET /trabajos/{id}`

Una llamada sincrónica mantiene la conexión abierta durante los 25 a 60 segundos del análisis. Eso complica los lotes y los despliegues detrás de un proxy con tiempo máximo de conexión. Cloudflare corta alrededor de los 100 segundos.

`POST /trabajos` recibe el mismo `multipart/form-data` que `/clasificar` y responde de inmediato:

```json
{ "trabajo": "kJ9vX2...", "estado": "en_cola", "posicion": 1 }
```

Consultá `GET /trabajos/{id}` o `GET /trabajos?id=...` hasta recibir `listo`, que incluye `resultado`, o `error`, que incluye `detail`.

Los estados posibles son:

- `en_cola`, con `posicion`. El valor `1` corresponde al próximo trabajo.
- `procesando`.
- `listo`.
- `error`.

Para cancelar un trabajo en cola, usá `DELETE /trabajos/{id}`, `DELETE /trabajos?id=...` o `POST /trabajos/cancelar?id=...`. La respuesta es `{"estado": "cancelado"}`.

Un trabajo que ya está `procesando` no puede detenerse y responde `409`. Si el trabajo terminó, `DELETE` borra su registro.

Otras reglas:

- Si la foto está en caché, el `POST` responde directamente con `{"estado": "listo", "resultado": ...}`.
- Los pedidos sincrónicos tienen prioridad sobre los trabajos en cola.
- `TRABAJOS_MAX` limita los pendientes. Su valor predeterminado es `10`; por encima devuelve `503`.
- `TRABAJOS_POR_IP` limita los pendientes por IP. Su valor predeterminado es `4`; por encima devuelve `429`.
- `TRABAJO_TTL` conserva el resultado durante `1800` segundos por defecto.
- `TRABAJO_ESPERA` permite esperar el turno durante `900` segundos por defecto.
- Los trabajos viven en la memoria del proceso y se pierden al reiniciar.
- Un `404` al consultar significa que el trabajo es desconocido o venció. En Completo (prueba), guardá la respuesta `202` con `consumo_api` y conciliá el cargo antes de reenviar la foto.
- El `POST` usa las mismas protecciones que `/clasificar`. Consultar el estado no consume cuota.

La portada, disponible en `GET /`, usa esta vía.

### `GET /salud`

Devuelve el estado del servicio: las clases del modelo, si la verificación está activa y qué modelos usa.

`modos_analisis` informa la disponibilidad de cada modo y el motivo cuando no
está habilitado. Esta respuesta no se guarda en caché.

En la portada, "Modo de análisis" empieza en Completo y se aplica a las fotos
que agregues después. Cada tarjeta permite elegir otro modo antes de enviarla.
Una vez enviado el análisis, sus reintentos conservan esa elección. "Volver a
analizar" crea un intento nuevo y conserva el resultado anterior; puede generar
otro consumo. El modo también aparece en las descargas JSON y CSV.

## Vehículos: patente por recorte y escena

### `POST /vehiculo`

Recibe `multipart/form-data` con `file` (obligatoria), `file_b` (opcional, la segunda foto del mismo reporte), `contexto` (texto del vecino, hasta 300 caracteres) y `modo` (`alto` si se omite). Mismos límites, cupo, cola y caché que `/clasificar`. Con barra final, como el resto.

Para cada foto ubica las chapas con un detector ONNX en CPU, recorta cada una con margen, la amplía y la leen el OCR local de chapas y los lectores de `LECTORES_CHAPA`. Una chapa se publica (`legible: true`) cuando al menos dos lecturas coinciden en la misma cadena válida y ninguna otra lectura válida la contradice. Un recorte de menos de `CHAPA_ANCHO_MINIMO` px (110) no se intenta: `motivo` pide la foto más cerca. `patente` a nivel respuesta sale cuando las fotos que leyeron algo coinciden en una sola chapa; dos distintas son dos vehículos y queda `null`.

`escena` sale del consenso de los verificadores configurados (al menos dos coincidencias por campo): `vehiculos_protagonistas`, `tipo`, `color`, `mismo_vehiculo` (solo con dos fotos), `infraccion` (`vereda`, `ochava`, `sumidero`, `doble_fila`, `senda_peatonal`, `rampa`, `garaje`, `cordon_amarillo`, `parada_colectivo`, `prohibido_estacionar`, `ciclovia`, `ninguna_visible`), `abandono` (`senales` y `nivel`), `personas_visibles` y `conductor_adentro`. `misma_escena` reutiliza `/comparar`. Lo que sostiene un solo lector queda en `en_duda`.

`escena.marca` y `escena.modelo` se devuelven por separado. Cada dato necesita al menos dos lecturas coincidentes del mismo vehículo protagonista. Una lectura insuficiente o un empate deja ese campo en `null`. Si la escena tiene varios protagonistas o las fotos muestran vehículos distintos, los dos campos quedan en `null`. Si ambas fotos tienen chapas corroboradas, el servicio compara las lecturas de cada chapa, incluidas las de una foto con varias. Si ninguna coincide entre las dos fotos, también queda vacía la patente del conjunto.

```bash
curl -s -F "file=@atras.jpg" -F "file_b=@contexto.jpg" -F "contexto=moto sobre la vereda" http://127.0.0.1:8080/vehiculo/
```

```json
{
  "version": "13",
  "fotos": [
    { "chapas": [ { "caja": [1120, 610, 1302, 756], "ancho_px": 182, "confianza_deteccion": 0.88,
                    "lecturas": { "ocr_local": "A123BCD", "grok_4_3": "A123BCD", "gemini_3_8_flash": null },
                    "ocr_local": { "lectura": "A123BCD", "confianza": 0.98 },
                    "patente": "A123BCD", "fuentes": 2, "legible": true, "motivo": null } ],
      "patente": "A123BCD", "motivo": null },
    { "chapas": [ { "ancho_px": 98, "legible": false, "motivo": "chapa muy chica (98 px de ancho): sacá la foto más cerca y de atrás", "..." : "..." } ],
      "patente": null, "motivo": "chapa muy chica (98 px de ancho): sacá la foto más cerca y de atrás" }
  ],
  "patente": "A123BCD", "motivo": null, "lectores": ["grok_4_3", "gemini_3_8_flash"],
  "escena": { "vehiculos_protagonistas": 1, "tipo": "moto", "marca": "Zanella", "modelo": null,
              "color": "negro", "mismo_vehiculo": "si",
              "infraccion": "vereda", "abandono": { "senales": ["cadena_candado"], "nivel": "bajo" },
              "personas_visibles": false, "conductor_adentro": false, "misma_escena": "si",
              "fuentes": 3, "en_duda": {}, "revisiones": [ { "modelo": "...", "ok": true, "motivo": "..." } ] },
  "modo": "alto", "modo_version": "...",
  "costo_api": 0.0046, "tokens_api": 9800, "tokens_api_completos": true
}
```

Sin `onnxruntime`, `open-image-models[onnx]` y `fast-plate-ocr[onnx]` instalados, el endpoint sigue respondiendo la `escena` y marca `motivo: "lectura de chapas no disponible"`. Los pesos (unos 25 MB) se descargan la primera vez a `MODELOS_CHAPAS_DIR` (`.modelos-chapas/` junto al código).

## Comparar dos fotos

### `POST /comparar`

Recibe `multipart/form-data` con `file_a` y `file_b` (mismos límites de tamaño y formato que `/clasificar`, cada una) y el `modo` opcional (`alto` si se omite). Con barra final, como el resto. Responde si las dos fotos muestran la **misma escena**: el mismo lugar y el mismo problema desde otro ángulo u otro momento (el mismo contenedor, la misma pila, el mismo vehículo). Otro lugar, otro problema u otro objeto es `no`; ante la duda, `no`.

```bash
curl -s -F "file_a=@una.jpg" -F "file_b=@otra.jpg" http://127.0.0.1:8080/comparar/
```

```json
{
  "version": "10",
  "misma": "si",
  "motivo": "Mismo contenedor gris frente a la puerta con la persiana roja.",
  "modelos": [
    { "modelo": "openai/gpt-5-mini", "ok": true, "misma": "si", "motivo": "..." }
  ],
  "arbitro": null,
  "modo": "alto", "modo_version": "...",
  "costo_api": 0.0012, "tokens_api": 2150, "tokens_api_completos": true
}
```

- `misma` vale `si`, `no` o `duda`. Un lector de visión alcanza cuando contesta `si` o `no`. Si contesta `duda` (o falla), se le pregunta a un segundo lector y el árbitro decide con las dos lecturas en una sola llamada más; `arbitro` trae esa decisión. Sin árbitro disponible vale la lectura decidida que haya, y si ninguna decide queda `duda`.
- `modelos` enumera las lecturas hechas (una o dos). No interviene ningún modelo local y no se publica ninguna lectura suya.
- Usa el mismo cupo, la misma cola y el mismo techo que `/clasificar`: ocupado devuelve `503` con `Retry-After`. El mismo par de fotos, en el mismo orden y modo, sale de la caché sin volver a pagar; un resultado apoyado en un corte de red no se guarda.
- Sin clave de OpenRouter responde `503`: no hay comparación degradada. La cuota diaria de verificaciones también la cubre.
- Un `modo` inválido o en la URL devuelve `422`, igual que en `/clasificar`.

## Configuración

La configuración se lee desde variables de entorno o `.env`. La lista completa está en [`.env.example`](.env.example).

| Variable | Valor predeterminado | Qué hace |
|---|---|---|
| `OPENROUTER_API_KEY` | vacía | Habilita la verificación cruzada. Nunca la subas al repositorio. |
| `VERIFICADORES` | tres modelos (ver `.env.example`) | Modelos de visión separados por coma. Podés configurar uno, dos, tres o más. Una categoría necesita al menos 2 fuentes y el modelo local cuenta como una. Las pasadas dirigidas agregan llamadas solo cuando se activan. La repregunta entre modelos se hace con 3 o más verificadores. |
| `VERIFICADORES_BAJO` | sin configurar | Un modelo para Económico. No usa árbitro ni especialista. Las comprobaciones que necesitan dos lectores externos quedan pendientes, sin bajar el requisito de evidencia. |
| `VERIFICADORES_MEDIO` | sin configurar | Dos modelos distintos para Equilibrado. El árbitro recibe solo texto y no puede confirmar una categoría de una fuente única. No usa el especialista. |
| `VERIFICADORES_ALTO` | hereda `VERIFICADORES` | Tres modelos distintos si se define explícitamente. Conserva el recorrido completo, incluido el especialista cuando está habilitado. |
| `ARBITRO` | `deepseek/deepseek-v4-flash` | Modelo que resuelve desacuerdos. Vacío desactiva el árbitro. Puede ser de texto o tener visión. |
| `ARBITRO_VE_FOTO` | apagado | Envía la foto al árbitro si este tiene visión. |
| `ARBITRO_CONFIRMA` | apagado | Permite que el árbitro confirme una categoría informada por una sola fuente. Está apagado por los resultados de la medición. |
| `UMBRAL` | `0.5` | Probabilidad mínima para que el modelo local proponga una categoría. |
| `HOST` / `PORT` | `127.0.0.1` / `8080` | Dirección y puerto de la API. |
| `VERIFICADOR_TIMEOUT` | `120` | Segundos por llamada a OpenRouter. |
| `VERIFICADOR_DEADLINE` | `180` | Tiempo máximo total de reintentos por modelo. |
| `OPENROUTER_PROVEEDORES_EXCLUIDOS` | vacío | Proveedores de OpenRouter que no se usan para ningún modelo, separados por comas con el nombre que informa OpenRouter (por ejemplo `OpenInference`). Se manda como `provider.ignore`. |
| `OPENROUTER_CACHE_PROMPTS` | `0` | Prueba opcional de afinidad por modelo y prefijo de sistema. Apagada hasta demostrar ahorro consistente. |
| `OPENROUTER_LOG_USO` | `1` | Registra tokens, caché y costo por intento en stderr. `0` lo apaga. |

Las listas nuevas se validan al iniciar. Definirlas vacías, repetir modelos o
usar una cantidad incorrecta deshabilita solo ese modo. Los ejemplos de
`.env.example` son candidatos para evaluar; no certifican una precisión ni un
ahorro. El modelo local sigue participando en los tres modos. Una misma fuente
puede recibir varias consultas, que cuentan en el consumo pero no como votos
independientes.

Los modelos de DeepSeek disponibles en OpenRouter no aceptan imágenes. Por eso el valor configurado por defecto interviene como árbitro de texto.

Si se activa, la afinidad usa `prompt_cache_key`, calculada con el modelo y los mensajes
iniciales de sistema. La foto y el contexto del vecino no forman parte de esa
clave. Cada pedido conserva todos sus mensajes: no se reutilizan respuestas de
otras fotos ni se recortan reglas, modelos o pasadas dirigidas. Los pedidos sin
prefijo de sistema, como la lectura de patente, mantienen el ruteo automático.
La conmutación automática entre proveedores conserva su configuración anterior.

En la prueba del 2026-09-05 comparé nueve fotos, tres modelos y ambos modos
(54 llamadas de primera pasada). El ruteo habitual costó USD 0,06716852 y la
clave estable, USD 0,06657341: 0,9% menos, con resultados inconsistentes entre
la muestra inicial y la segunda tanda. Ambos reutilizaron cerca del 75% de
los tokens de entrada. La muestra es chica, comparte cachés del proveedor y
las respuestas varían entre ejecuciones; no demuestra ahorro atribuible al cambio
ni equivalencia estadística de calidad. Por eso la afinidad sigue apagada.

El ahorro depende de los aciertos de caché reales del proveedor, la frecuencia de pedidos y
la vigencia de su caché. No se activan puntos de corte de caché ni almacenamiento
explícito pago. Los registros `openrouter_uso` permiten medirlo sin llamadas extra:
incluyen etapa, modelo, tokens de entrada/salida/razonamiento, `cached_tokens`,
`cache_write_tokens`, costo, duración, proveedor e identificador de generación.
Un campo ausente queda en `null`, no en cero. Los intentos fallidos o truncados
también quedan registrados; un fallo de red puede tener un costo que la API no
alcanzó a informar. No se registran fotos, contexto, prompts ni respuestas.
En producción van al log privado `arranque.log`; su retención y rotación quedan
a cargo del despliegue, igual que el resto del log del servicio.
Ver [caché de prompts](https://openrouter.ai/docs/guides/best-practices/prompt-caching)
y [contabilidad de uso](https://openrouter.ai/docs/cookbook/administration/usage-accounting).

## Si publicás la API

Cada foto en Completo usa entre 25 y 60 segundos de CPU y una llamada paga a OpenRouter por verificador, tres por defecto, más una llamada corta de encuadre por verificador (#114), las pasadas dirigidas que se activen y, si hay una disputa, la llamada al árbitro. Económico y Equilibrado usan menos llamadas.

`/clasificar` incluye estos límites:

| Variable | Valor predeterminado | Qué hace |
|---|---|---|
| `MAX_BYTES` | `10485760` (10 MB) | Tamaño máximo del archivo. Si lo supera, responde `413`. |
| `MAX_PIXELES` | `25000000` | Cantidad máxima de píxeles. Frena bombas de descompresión y responde `400`. |
| `CONCURRENCIA` | `1` | Clasificaciones simultáneas. Si se supera, responde `503`. |
| `RATE_LIMITE` / `RATE_VENTANA` | `60` / `3600` | Solicitudes permitidas por IP dentro de la ventana en segundos. Si se supera, responde `429` con `Retry-After`. `0` desactiva el límite. |
| `CUOTA_DIARIA` | `500` | Máximo global de fotos verificadas por día. Al superarlo, la API responde en modo degradado. `0` desactiva la cuota. |
| `API_TOKEN` | vacío | Si tiene un valor, `POST /clasificar` exige el encabezado `X-Api-Token`. |
| `CACHE_MAX` | `128` | Cantidad de respuestas guardadas por hash de foto. |
| `CONFIAR_PROXY` | apagado | Usa `X-Forwarded-For` para calcular el límite por IP. |

Si hay un proxy, activá `CONFIAR_PROXY` y configurá el proxy para reemplazar el `X-Forwarded-For` enviado por el cliente. Sin `CONFIAR_PROXY`, todas las conexiones pueden aparecer como `127.0.0.1` y compartir una sola cuota. Si lo activás sin reemplazar el encabezado, un cliente puede rotarlo para evitar el límite. Sin proxy, dejalo apagado.

También conviene configurar un límite de tamaño de cuerpo en el proxy, como `client_max_body_size` en nginx, y un tope mensual de gasto para una clave de OpenRouter dedicada al servicio. `CUOTA_DIARIA` pertenece al proceso y se reinicia junto con él.

Una solicitud `multipart/form-data` no dispara el preflight de CORS. Cualquier página puede llamar al endpoint, por lo que el límite por IP y el token son las barreras disponibles.

El límite por IP y el de concurrencia viven en la memoria del proceso. Si ejecutás varias instancias, tenés que moverlos al proxy o a un almacenamiento compartido.

## Contexto e inyección de prompt

El contenido de `contexto` y cualquier texto visible dentro de la foto llegan a los modelos. Ambos se tratan como datos no confiables.

- La rúbrica se envía en un mensaje `system`. El texto del usuario va en `user`. El árbitro usa la misma separación.
- Las categorías se deciden por los objetos visibles. Un texto dirigido a quien analiza la imagen no cuenta como evidencia.
- Las descripciones tienen longitud limitada y no incluyen caracteres de control.

Los verificadores usan la misma foto y el mismo prompt, así que no son fuentes independientes. Una inyección que funcione en dos modelos alcanza para formar consenso.

`CONSENSO_VLM_SOLO=arbitro` envía esas categorías al árbitro, pero no es el valor por defecto porque una evaluación no pudo demostrar que ayudara. El comportamiento está implementado en [`verificador.py`](verificador.py) y evaluado en [`eval/`](eval/).

`descripcion` es texto generado por un modelo y puede estar influido por quien subió la foto. Escapalo antes de insertarlo en HTML y no abras reportes automáticos sin revisión humana.

## Si un proveedor se cuelga

Las llamadas a OpenRouter tienen un límite absoluto de tiempo, no solo un tiempo de espera por operación del socket. `urllib` reinicia su timeout con cada byte, por lo que los paquetes que mantienen viva la conexión mientras un modelo genera una respuesta podrían dejar un hilo esperando indefinidamente. Cuando se cumple el plazo, el servicio ejecuta `shutdown()` sobre el socket.

Esto ya pasó: un hilo quedó ocupado y, con `CONCURRENCIA=1`, todas las llamadas a `/clasificar` devolvieron `503` hasta reiniciar. Mientras tanto, `/salud` siguió respondiendo `200`.

`TECHO_TRABAJO` funciona como última protección y tiene un valor predeterminado de `600` segundos. Al superar ese tiempo, el trabajo se considera perdido y libera su cupo. El hilo continúa vivo porque Python no permite matarlo, pero el servicio vuelve a aceptar trabajo.

## Privacidad

Sin verificación, el modelo local procesa la foto en el mismo equipo donde está instalada la API y no la envía a ningún lado.

Con la verificación activa, la imagen se reduce a 1024 px y se envía a los modelos configurados mediante OpenRouter. Revisá las políticas de datos de esos proveedores antes de procesar fotos sensibles.

El texto de `contexto` también llega a los modelos, pero no vuelve en la respuesta. En reportes de vehículos puede aparecer la `patente` leída de la chapa visible, que es el dato requerido por el trámite. Nunca se toma del texto escrito por el vecino.

Las descripciones de los modelos forman parte de la respuesta y pueden transcribir texto visible en la imagen. Si eso representa un problema, no guardes las respuestas.

## Licencia

[MIT](LICENSE)

Cuando una persona está confirmada, una propuesta local de escombros no basta
para mantener una duda después de dos revisiones de material visible incompatible.
La exclusión exige revisores distintos, evidencia y ausencia de bolsas opacas
y de una lectura de escombros visibles. Una lectura sin pila puede ser neutral.
Fallas, contenido oculto, afirmación vecinal o conflicto conservan la revisión.
La descripción respalda a la persona confirmada; los fallos técnicos siguen
publicados aunque se haya resuelto la categoría de residuos.

La revisión dirigida de escombros distingue piezas grandes de cerámica o
revestimiento descartadas como objetos de una acumulación de cascote. Evalúa
por separado paneles y recipientes fuera de los bolsones; la duda sobre el
contenido de estos últimos no borra un retiro independiente corroborado.
Un bolsón aparentemente vacío no demuestra contenido de obra, y un recipiente
ambiguo no recibe una identidad ni un contenido inventados.

La comprobación de encuadre distingue la falta de referencias para ubicar una
intervención del contenido oculto de una bolsa y del ámbito privado. Algunas
piezas cortadas no exigen otra foto si se puede estimar la intervención y se ve
su apoyo. Un detalle sin piso ni entorno sigue necesitando una toma más abierta.

En Completo, si falta recolección y hay candidatos de retiros, una pregunta
independiente revisa residuos comunes expuestos en la foto completa y sus dos
mitades. Requiere dos lectores distintos que corroboren la misma clase visible,
con descarte y ubicación públicos. Si hay un candidato de situación de calle,
conserva el recorrido específico de pertenencias y no ejecuta esta recuperación.
Bolsas cerradas, sacos de obra y componentes
sin coincidencia no crean una solicitud. Un ámbito privado, un fallo de lectura
o una foto rechazada impiden recuperarla. La decisión conserva los otros
servicios confirmados y las lecturas anteriores en `revision_omisiones`.

La lectura de montaje identifica el panel y la unión visible con el cuerpo,
sin inferir una bisagra por su ubicación. Conserva la evidencia de `pieza` y
`union` cuando el lector la devuelve. La abertura sola no prueba ausencia de
tapa; las paredes laterales y la barra de izado tampoco sustituyen al panel.
Se conserva el veto por cualquier lectura montada o articulada.

La visibilidad de la zona superior se registra por separado del montaje. Si un
lector ve que esa zona está fuera de la foto, no se confirma ausencia ni una
pieza suelta por las otras lecturas. No se convierte esa falta de encuadre en
una tapa sana. La segunda mirada conserva su lectura completa para que el
resultado final deje una reparación de cubierta no evaluable para revisión,
sin borrar daños independientes del cuerpo ni declaraciones vecinales.

La referencia de cordón v2 incorpora un negativo humano de desarrollo para
separar juntas entre piezas y averías del piso de rotura del cuerpo del cordón.
Conserva la exigencia de tres lecturas estructurales concordantes. Una lectura
estructural contra dos negativas queda para revisión, sin reparación automática.
Los ejemplos se usan para calibrar; no se cuentan como validación independiente.

Cuando todos los revisores de material encuentran bolsas opacas, la fusión del
modelo local con un único lector no confirma escombros. Queda para aclarar el
contenido y conserva los retiros independientes. Dos lecturas visuales propias
o una declaración vecinal validada conservan sus recorridos anteriores. La
ubicación y el porte de una bolsa no suman un testigo del material oculto.

La candidata de comprobación de vereda separa el plano peatonal de la tapa,
el cordón y el asiento puntual de un poste. Ubica el paso por sus límites y
continuidad, incluso cuando cambia de baldosas a adoquines. Un registro puede
tener brocal de mampostería y no requiere un marco metálico. En Completo, una reparación visual de vereda
necesita dos lecturas de hueco o desnivel franco propio. Dos negativas sin una
lectura estructural dejan esa reparación sin corroborar; un desacuerdo o fallo
la deja para revisión. Una candidata pendiente también puede recuperarse con
dos lecturas estructurales nuevas, sin repetir votos locales ni borrar una
persona u otro servicio confirmado. Las fotos rechazadas no se recuperan.
Si hay un registro de servicio corroborado y un lector atribuye el hueco a ese
registro, la reparación genérica queda para revisión aunque dos lectores
digan rotura: falta acuerdo sobre si es otro objeto. La rotura independiente
concordante se conserva junto con el registro. Conserva otros servicios, declaraciones vecinales y la
traza anterior. La candidata sigue sin publicar: falta completar su comprobación visual y
repetir el recorrido publicado con las fotos originales recuperadas.

### Semáforos en Completo (prueba)

En `/clasificar` con `modo=prueba`, la decisión visual puede incluir el objeto
`semaforo` con `tipo`, `problema` y `evidencia`. La lectura corresponde al
cabezal afectado. Si la foto no permite identificarlo, el tipo y el problema
quedan como `indeterminado`. El objeto puede faltar si la imagen no muestra
un semáforo relevante o si la lectura falló.

Los tipos reconocidos son `vehicular`, `peatonal`, `bicisenda` y `escolar`.
Los daños visibles son `girado_obstruido`, `caido_chocado`, `visera_rota`
y `visera_faltante`. Una foto fija no alcanza para confirmar fallas eléctricas
ni de sincronización. El campo es independiente de `problemas` y utiliza la
misma llamada de decisión.
