# Semana 2 · Ingestión y trazabilidad

## Definición

`ingest_log(paths, *, allowed_root, storage, metadata=None)` recibe una ruta o una lista de rutas locales en orden. Las rutas relativas se resuelven desde `allowed_root`. Se rechazan rutas inexistentes, duplicadas, directorios y rutas cuyo destino resuelto queda fuera de la raíz. La raíz y el almacenamiento los configura el programa llamador, no el contenido del log; usar directorios locales de confianza y no modificar los archivos durante la captura.

`metadata` admite `encoding` (opcional, aplicado a todos los archivos de la llamada) y `known_truncated` (booleano, falso por defecto). Para entradas con distintas codificaciones explícitas, usar llamadas separadas. La lectura detecta BOM UTF-8 y UTF-16 LE/BE. Con BOM o codificación indicada, la decodificación es estricta. Un BOM incompatible, bytes inválidos en modo estricto o NUL producen decode_error: se conserva la copia binaria y se descarta el índice incompleto de ese archivo. Para Windows-1252 o UTF-16 sin BOM, indicar la codificación.

Sin BOM ni codificación indicada se interpreta UTF-8. Cada secuencia contigua de bytes inválidos se representa como � en el índice; no se modifica la copia binaria ni se adivina otra codificación. La advertencia decode_replacement indica archivo, línea (desde 1), byte_offset (desde 0 en la copia original) y byte_length. Cada línea afectada se marca decoding_lossy: true; su texto_original es una representación con sustitución. Se conserva para consulta, se excluye de la extracción automática de evidencia y corta cualquier bloque multilínea. La ingesta queda partial; no se declara PASS con evidencia incompleta, pero se conserva un fallo inequívoco en una línea intacta.

La respuesta cumple [ingestion.schema.json](esquemas/ingestion.schema.json). Cada fila JSONL cumple [linea.schema.json](esquemas/linea.schema.json). Campos principales:

| Campo | Regla |
|---|---|
| `schema_version` | Versión del contrato producido, actualmente `1.1`. Es independiente de la versión de fichas manuales. |
| `run_id` | UUID aleatorio con prefijo `R-`. Una llamada aceptada registra una instantánea nueva, aunque el contenido sea idéntico; no se deduplica por hash. |
| `event_id` | Identidad provisional de captura: `run_id:file_id:número_de_línea`. Identifica una línea, no un evento semántico UVM ni un ID de la ficha manual. El parser futuro podrá referenciar intervalos de estas líneas. |
| `test_name` | Nombre anunciado por `UVM_INFO [RNTST] Running test ...`, con `UVM_TESTNAME` como respaldo. Se conservan todas las observaciones y sus referencias. Nombres discrepantes producen advertencia y captura parcial. Varios nombres RNTST distintos dejan el nombre en `null`. |
| `status` | `ok`: captura aceptada sin errores de decodificación, recorte conocido ni conflicto de test. `partial`: alguna de esas condiciones, con evidencia disponible. `invalid_input`: no se crea corrida. No representa PASS/FAIL de simulación. |
| `data`, `warnings`, `provenance` | Totales de captura, observaciones del nombre y pista de formato UVM si aparece el argumento; advertencias de ingestión; ruta original relativa, archivos de salida, SHA-256, tamaño, codificación y líneas por archivo. La pista no certifica el formato y las advertencias de captura no son UVM_WARNING. |

Una entrada vacía, sólo BOM o sólo espacios produce `empty_content` sin inventar eventos. Se conservan líneas en blanco cuando existen. La ausencia de terminador final se reporta aparte y **no demuestra truncamiento**. Los recortes controlados usan el metadato del manifiesto; para un archivo desconocido no se infiere el estado de la simulación a partir del fin del archivo. Los fallos de E/S al copiar o guardar se propagan al llamador; no se publica una corrida a medio escribir.

La publicación final mediante cambio de nombre reintenta hasta seis veces los errores de Windows 5, 32 y 33. Las cinco esperas son de 0,05, 0,1, 0,2, 0,4 y 0,8 segundos. Un bloqueo persistente se propaga después de los reintentos. Los demás errores de publicación se propagan directamente. Las capturas se preparan completas antes de este paso y el directorio temporal se limpia al salir.

## Construcción y ejecución

Python 3.10 o superior. Ingestión con biblioteca estándar; las pruebas usan `jsonschema` para validar los contratos. Desde la raíz del proyecto:

```powershell
python -B -m unittest semana_2.test_ingestion -v
```

Uso desde Python:

```python
from semana_2.ingestion import ingest_log

resultado = ingest_log(
    "pruebas_funcionales_logs/casos/N01_pass_limpio.log",
    allowed_root=".",
    storage="semana_2/capturas_locales",
)
```

No requiere una interfaz de comandos propia. Los conjuntos de entrada y sus `manifest.json` permanecen en sus carpetas originales. La suite lee 43 casos de robustez, 8 sintéticos funcionales y 2 controles AXI4; en el complemento sólo comprueba lectura, bytes y líneas de evidencia, no el resultado funcional esperado.

## Capturar y verificar una referencia

Cada directorio `<storage>/<run_id>/` contiene `manifest.json`, copias binarias `F0001.log` y, cuando se puede decodificar o recuperar el texto, registros `F0001.jsonl` (un objeto JSON UTF-8 por línea física). Se prepara en un directorio temporal y se publica al terminar. El programa no sobrescribe corridas publicadas; el hash permite detectar modificaciones externas, no impide editarlas manualmente.

Las líneas se numeran desde 1, cuentan líneas vacías y conservan espacios, prefijos y terminador separado (LF, CRLF, CR o ninguno). El BOM es metadato de codificación y no parte del mensaje. La copia original permite verificar los bytes completos. Para rastrear una referencia, buscar `file_id` en el manifiesto, comprobar SHA-256 de la copia y leer el intervalo inclusivo señalado. Los ejemplos generados se encuentran en `ejemplos/`.

Las cinco fichas de semana 1 siguen siendo anotaciones independientes. La prueba de trazabilidad lee el log de cada ficha, comprueba su hash y reconstruye por intervalos los 24 fragmentos seleccionados. Esto no certifica inventario exhaustivo ni clasificación.

## Diseño de correlación (sólo contrato conceptual)

- Identidad propuesta: corrida, test y seed si constan, interfaz/canal y sentido, ID de transacción, ocurrencia y segmento de reset/flush; beat si aplica. Una dirección de memoria o un dato igual no identifica por sí solo una transacción.
- Comparar únicamente campos acordados por protocolo (datos/huella y control), con reglas de transformación, reordenamiento, reintentos, descartes y relaciones 1:N documentadas. Referenciar ambas evidencias por archivo y líneas.
- `NOT_OBSERVABLE` cuando falta evidencia suficiente de publicación o recepción. `ambiguous` describe un emparejamiento no resoluble aun con mensajes de ambos lados. `MATCH`, `LOSS` y `DIVERGENCE` requieren evidencia comparable; la falta de un log no es pérdida de transacción. La obligatoriedad para aceptación depende del test y es independiente del resultado funcional.
- La ingestión no emite estados de correlación: todavía no reconoce publicaciones, recepciones ni campos semánticos. Las cinco fichas de desarrollo conservan su observabilidad anotada de la semana 1.

## Organización final

La estructura existente separa anotaciones, fuentes y conjuntos de pruebas. El módulo incluye captura, extracción acotada de metadatos y evidencia funcional, y bloques multilínea candidatos. El parser semántico completo, las consultas y el correlacionador corresponden a etapas posteriores.

## Pruebas con los lotes externos de Vivado

`VivadoCorpusTests` en `test_ingestion.py` busca los conjuntos `uvm_projects_vivado` y `uvm_projects_vivado_variants` en la carpeta hermana `Archivos-adicionales-residencia`. Se puede configurar otra ubicación mediante `RCA_DATOS_EXTERNOS`. Si falta un conjunto, la prueba informa explícitamente que fue omitida. Un índice presente pero inválido produce un fallo.

Las pruebas recorren todos los logs de `cases`, `historical_candidates` y `auxiliary_result_logs` de sus índices, procesando una sola vez cada ruta compartida dentro de cada conjunto. Cada archivo se captura mediante la entrada pública `ingest_log`. Se comprueban hash y tamaño recibidos, copia binaria, manifiesto, reconstrucción de todas las líneas y terminadores, referencias de evidencia y bloques multilínea. Se valida el esquema de todas las respuestas y de registros representativos. La comparación del diccionario completo de cada registro comprueba los campos de todas las líneas. Las variantes también comprueban su nombre y verbosidad contra los metadatos de referencia.

Además se descubren archivos `.log`, `.out`, `.rpt`, `.lst`, `.jou` y `transcript` presentes en los lotes que quedaron fuera de los índices, incluidos archivos vacíos y salidas binarias de herramientas. Su hash inicial se calcula al descubrirlos. El informe distingue cuántos logs proceden del índice y cuántos se descubrieron durante las pruebas. Para las líneas recuperadas de UTF-8 inválido se verifican también los offsets y longitudes de todas las secuencias sustituidas.

Todos los archivos temporales de las pruebas se crean dentro de `semana_2` y se eliminan después de cada captura. Los conjuntos externos se abren para lectura. Se vuelve a comprobar el hash de cada fuente al finalizar su verificación. Los recortes conocidos se transmiten mediante `known_truncated`.

Para ejecutar únicamente las pruebas locales rápidas se puede usar lo siguiente.

```powershell
python -B -m unittest semana_2.test_ingestion.IngestionTests -v
```

Para ejecutar también los lotes completos y guardar un informe detallado se puede usar lo siguiente desde la raíz del proyecto.

```powershell
$env:RCA_INFORME_INGESTION = 'semana_2/resultados_pruebas_vivado.json'
python -B -m unittest semana_2.test_ingestion -v
```

La ruta del informe debe pertenecer al proyecto principal. El informe registra resultados por archivo y errores de prueba. La etiqueta del ejecutor del asesor y `data.functional_evidence.result` se presentan por separado. El ejecutor usa el resumen UVM como criterio de éxito. El lector requiere marcador positivo y cierre, además de captura completa y evidencia consistente. Los errores explícitos de herramienta o UVM prevalecen. Las assertions externas a UVM requieren evaluación de RCA según la regla siguiente.

## Assertions pendientes de RCA

La regla acordada conserva las assertions fallidas en `data.functional_evidence.assertions`, con `file_id`, `event_id` y línea. Incluye mensajes `ASSERT FAIL`, `Assertion failed`, `Assertion violation` y assertions con nombre. Una assertion externa a UVM produce `INDETERMINADO`, incluso si hay `TEST PASSED`, resumen UVM sin errores o `$finish`. La advertencia `assertion_requires_review` indica que RCA debe evaluar el testbench y la infraestructura. El diagnóstico causal queda pendiente.

Los mensajes `UVM_ERROR`, `UVM_FATAL`, los conteos UVM positivos y `TEST FAILED` conservan su precedencia de `FAIL`, incluso si mencionan una assertion. Otros errores explícitos también conservan esa precedencia. Por ejemplo, `ERROR: $cast failed` se clasifica como error de conversión y produce `FAIL`.

`data.functional_evidence.error_counts` conserva los conteos agregados `Errors: n` con su referencia. Si el mismo archivo contiene assertions, ese agregado requiere evaluación junto a las assertions y permite `INDETERMINADO`. Un conteo positivo en otro archivo o un error explícito independiente siguen aportando evidencia de `FAIL`.

El estado de captura `status` conserva su significado de integridad. Una assertion íntegra puede producir una captura `ok` con resultado funcional `INDETERMINADO`. Las líneas con pérdida de decodificación permanecen excluidas de la extracción automática de evidencia. Los nuevos campos son adiciones a la versión 1.1. Las capturas históricas pueden carecer de estas listas.
