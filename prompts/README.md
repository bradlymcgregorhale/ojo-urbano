# Prompts de análisis

Para revisar una categoría, abrí su archivo en `rubrica/categorias/`. Por
ejemplo, [retiro_escombros.txt](rubrica/categorias/retiro_escombros.txt) define
qué cuenta como escombros y qué queda afuera. La pasada dirigida que vuelve a
mirar las bolsas está en [segundas_miradas/escombros.txt](segundas_miradas/escombros.txt).

| Archivos | Dónde se usan |
| --- | --- |
| `rubrica/general.txt` y `rubrica/categorias/*.txt` | Política de la primera pasada, en el mensaje `system` de cada verificador. Incluye gravedad, evidencia y formato de respuesta. |
| `primera_pasada/*.txt` | Mensaje `user` que acompaña la foto, con el contexto vecinal y las prestaciones candidatas cuando corresponde. |
| `segundas_miradas/*.txt` | Auditorías de escombros, presencia, subtipo, base, postes, daño, volcado, desborde y voluminosos. |
| `dirigidos/*.txt` | Lectura de patente, pregunta abierta, búsqueda de un objeto concreto y alcance del retiro de escombros. |
| `prueba/marcianos.txt` | En Completo (prueba), la primera lectura, la decisión y la consulta de venta distinguen una conservadora preparada para despachar helados de un carro de compras o de traslado. La regla de `prueba/pedidos.txt` evalúa por separado la compatibilidad con el mensaje. |
| `prueba/carga.txt` y `prueba/grupos_carga.txt` | La lectura de carga revisa la postura, el llenado, la forma, el polvo y el material visible en las bolsas. Si ya figura recolección, Completo (prueba) sin reservas también compara la pila con los residuos que están aparte. |
| `arbitro/*.txt` | Sistema del árbitro y bloques del mensaje de usuario para resolver disputas y redactar la descripción. |
| `contexto/*.txt` | Clasificación del reclamo escrito cuando la foto no corresponde. |
| `compartidos/subtipo_humedos.txt` | Regla única del color del contenedor de húmedos, insertada en la rúbrica y en la segunda mirada de subtipo. |
| `compartidos/evaluacion_foto.txt` | Ámbito, calidad y encuadre (`evaluacion_foto`) en la primera pasada de cada verificador. El encuadre que se publica no sale de acá: lo decide `dirigidos/encuadre_higiene.txt`. |
| `dirigidos/encuadre_higiene.txt` | Pregunta separada de encuadre a cada lector, después de la primera pasada (#114): criterio de la cuadrilla de Higiene, extensión completa del material retirable y entorno inmediato; un objeto fijo dañado (contenedor, cesto, buzón eléctrico, vereda, cordón) alcanza con el objeto y el daño. Reemplaza `contexto_suficiente` y `motivos_contexto` de cada lector; sin lectura válida se conserva la primera pasada. Corre con dos o más lectores; `PREGUNTA_ENCUADRE=0` la apaga. Medida dentro de la rúbrica el criterio se diluía (H0174 y H0185 quedaban suficientes 2 a 1), por eso va aparte. |
| `compartidos/prioridad.txt` | Pedido de `prioridad_propuesta` en la primera pasada de cada verificador. |
| `compartidos/prioridad_dano_confirmado.txt` | Compara el daño corroborado con los otros trabajos visibles. |
| `compartidos/prioridad_comparacion.txt` | Comparación dirigida, solo en Completo, cuando esas propuestas no coinciden o una revisión posterior confirma un cordón roto y los lectores eligieron limpieza por la escena. No agrega un cuarto verificador ni cambia la clasificación. |
| `inventario/presencia.txt` | Comprobación de presencia de contenedores, solo en Completo y solo cuando el especialista deja una duda visual válida. Cada lector recibe la foto sin inventario ni votos previos; tres `presente=false` con evidencia confirman `tipos=[]`, y un `null` conserva la revisión. `especialista_contenedores.py` lo lee tal cual, sin continuaciones ni inserciones. |

`verificador.py` decide cuándo usar cada prompt, arma los datos del caso y
procesa las respuestas. Los umbrales, vetos y reglas de consenso están ahí.
Las pasadas dirigidas se activan según los votos y la configuración; no todas
se ejecutan para cada foto.

`dirigidos/alcance_escombros.txt` separa ubicación, presentación, contenido
visible y testimonio vecinal. No recibe puntajes locales ni votos anteriores.
`politica_escombros.py` aplica esa revisión al final del pipeline de
`servidor.py`, después de la fusión y del ruteo textual. La primera pasada
conserva su exigencia de evidencia visual; el contenido oculto aceptado por
testimonio se marca aparte, sin crear votos visuales.

`dirigidos/obra_servicios_contexto.txt` se usa sólo si aparece el código
`154014`. Comprueba que el texto describa el reclamo específico de obras de
servicios públicos que dificultan el paso, no cualquier refacción. No recibe
la foto ni convierte ese código en un alias del retiro de escombros.

## Cómo editar

Los archivos son texto UTF-8. Una barra invertida al final de una línea une
esa línea con la siguiente, sin agregar ni quitar espacios. El espacio al
principio de la continuación separa las palabras:

```text
Primera parte del criterio\
 y continuación del mismo criterio.
```

Eso llega al modelo como `Primera parte del criterio y continuación del mismo criterio.`
Un salto sin barra sí llega al modelo. El cargador quita solo el último salto
del archivo, que es el cierre del archivo de texto. Si el prompt debe terminar
en un salto, dejá una línea vacía al final. Así podemos ajustar el ancho de las
líneas para leer los diffs sin cambiar el texto enviado.

`rubrica/general.txt` tiene dos inserciones: `{{CATEGORIAS}}` y
`{{REGLA_SUBTIPO_HUMEDOS}}`. `__init__.py` arma la rúbrica en el orden explícito
de `RUBRICA_CATEGORIAS`; de esa misma lista sale `_RUBRICA_KEYS`. Para agregar
una categoría detallada hay que agregar su archivo y su entrada en esa lista.
`{RESTANTES}` se completa después con las categorías del catálogo que no
tienen un criterio propio.

Las plantillas que reciben datos usan `str.format`: campos como `{contexto}`,
`{categorias}` o `{tipo}`. En esas plantillas, las llaves literales del JSON
se escriben dobles, `{{` y `}}`. Los archivos que no reciben datos conservan
las llaves simples. La llamada en `verificador.py` muestra qué campos recibe
cada plantilla. El contexto y las evidencias se serializan como JSON antes
de insertarse; su contenido no se vuelve a interpretar como plantilla.

Cuando cambies un criterio, revisá también la pasada dirigida y el bloque
del árbitro que hablen de ese caso. Solo la regla de subtipo de húmedos tiene
una copia compartida; las demás coincidencias de política necesitan revisión.

## Pruebas y despliegue

Corré `.venv/bin/python pruebas.py`. Las pruebas de frases y de comportamiento
siguen leyendo las constantes de `verificador.py`. También hay huellas SHA-256
en `huellas.json` para detectar cambios en el texto completo de los prompts y
en mensajes armados con datos de prueba. Si cambiás la política a propósito,
revisá la diferencia antes de actualizar la huella correspondiente.

Los textos se cargan una vez al importar, con rutas relativas a este paquete.
El proceso puede arrancar desde otro directorio. Un archivo faltante impide
el arranque y muestra su ruta.

Al desplegar, copiá `prompts/` completo junto con `verificador.py`,
`servidor.py` y `politica_escombros.py` antes de reiniciar el servicio.
Copiar solo `verificador.py` no alcanza. Los cambios
en los textos necesitan reinicio para entrar en uso.

`rubrica/categorias/buzon_electrico.txt` (#115) corresponde a la prestación de la
Ciudad 1641314335507, "Buzón eléctrico en mal estado o abandonado". Ese código
queda en `categorias.json` como metadato interno (`prestacion`); la API pública
sigue publicando solo `key` y `nombre`. La categoría no tiene clase en el modelo
local: se confirma con dos lectores, como las demás sin voto local.


`dirigidos/recoleccion_pertenencias.txt` se usa cuando la primera pasada confirma
`situacion_calle` y propone `recoleccion`. Separa residuos descartados de cartón,
textiles u otros objetos usados por una persona. La confirmación de recolección
exige dos lectores distintos que identifiquen un descarte independiente, con
objeto, ubicación y evidencia. Datos incompletos o una lectura incierta dejan la
categoría pendiente. Dos lecturas que solo ven pertenencias retiran esa propuesta.
Esta auditoría reemplaza la repregunta de recolección marginal en esas escenas;
si la recolección ya tenía consenso, agrega esa comprobación. No se activa en
escenas sin una persona confirmada. No modifica el reconocimiento de la persona.

La prueba `test_recoleccion_pertenencias.py`, incluida en `pruebas.py`, reproduce
la confusión y protege escenas mixtas, recolección sin persona, modos con dos
lectores, fallos y datos incompletos, sin inferencias ni pesos. Los cambios de este
prompt también requieren una comprobación con fotos de desarrollo; las pruebas
sintéticas no miden exactitud visual.

`dirigidos/voluminosos_pertenencias.txt` aplica la misma exigencia a
`retiro_muebles` cuando `situacion_calle` está confirmada. Dos lectores deben
identificar un objeto voluminoso descartado aparte de la persona, su cama y sus
pertenencias, con identidad, ubicación y evidencia visible de descarte. Un objeto
cubierto sin identidad distinguible queda sin confirmar. La ubicación en la
vereda no demuestra abandono. Esta auditoría se realiza aun cuando el retiro ya
tenía consenso; si falta un lector o no alcanza la evidencia, no publica el retiro.
No agrega pasadas a escenas sin persona confirmada. Las pruebas del mismo módulo
protegen también escenas mixtas, ambos retiros simultáneos y errores de lectura.

Cuando esta auditoría no corrobora un descarte, la descripción pública se arma
con evidencia de una categoría confirmada y nombres de los otros confirmados.
Conserva la descripción anterior en `detalle_descripcion`; las lecturas crudas
siguen disponibles. El motivo de un retiro posible explica la falta de descarte
independiente, aun si el árbitro había recomendado confirmarlo. No modifica
clasificación, prioridad, costo ni cantidad de inferencias.

La rúbrica y los criterios de Completo (prueba) usan `retiro_muebles` para los
voluminosos descartados, incluidos paneles gruesos, tapas de telgopor y objetos
urbanos desmontados. Las piezas todavía instaladas o en uso quedan fuera del
retiro. Las lecturas que usen la clave anterior tienen que describir un objeto
grande descartado para aportar un voto a `retiro_muebles`.
