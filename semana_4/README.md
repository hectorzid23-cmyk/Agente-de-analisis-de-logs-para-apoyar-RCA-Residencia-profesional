# Semana 4 · Resumen, contexto, señales y CLI

Las consultas leen capturas de la semana 2 mediante el índice de la semana 3. Usa Python 3.10 o superior desde la raíz del proyecto. La API y los comandos funcionan con la biblioteca estándar.

## API de Python

Importa las funciones de `semana_4.consultas`. Todas requieren `storage` como argumento nombrado. `RunIndex(run_id, *, storage)` permite consultar la misma captura varias veces con los métodos correspondientes, sin repetir la construcción del índice. También ofrece `count_events` y `search_events` de la semana 3.

| Función | Parámetros aparte de `run_id` y `storage` | Devuelve en `data` |
|---|---|---|
| `get_log_summary` | `scope=None` | `counts`, `functional_result`, `correlation`, `warning_clues`, `relevant_errors` y `time_windows`. |
| `get_event_context` | `event_id`, `before=5`, `after=5` | Evento, líneas físicas, eventos vecinos y referencias de señales y de fuentes. |
| `get_signal_refs` | `event_id=None`, `signal_path=None`, `limit=20`, `cursor=None` | `status`, `total_matches`, `occurrences`, `next_cursor`. Exige exactamente un selector. |

Las respuestas incluyen `schema_version`, `run_id`, `test_name`, `status`, `query`, `data`, `warnings` y `provenance`. `status` describe la consulta y la integridad de la captura. Puede valer `ok`, `partial`, `not_found` o `invalid_input`. Una captura parcial legible conserva datos. Una captura ausente o con registros ilegibles devuelve `data: null` y una advertencia. `warnings` del sobre contiene advertencias de captura o consulta. Las pistas registradas como `UVM_WARNING` se muestran en `data.warning_clues` del resumen.

### Resumen

`scope` acepta los mismos filtros que `count_events`. Filtra los conteos de mensajes individuales, pistas, errores y ventanas. El contraste con el agregado UVM en `counts.uvm_summary`, el dictamen en `functional_result` y la evidencia disponible de la correlación en `correlation` se calculan sobre la corrida completa y se identifican mediante `scope: full_run_unfiltered`.

`functional_result` conserva `result`, `reason_code`, `evidence_count` y `evidence` de semana 3, y añade `reason` en español. Cuando el resultado es `INDETERMINADO`, explica qué evidencia falta o qué contradicción se debe resolver. `correlation` incluye conteos y hasta diez referencias por lado. `NOT_OBSERVABLE` identifica la ausencia de publicaciones, recepciones o ambas. `NOT_EVALUATED` indica que se observaron mensajes de ambos lados y que el emparejamiento corresponde a la correlación de transacciones prevista para la semana 5.

Las pistas, errores y ventanas devuelven `total` y hasta diez `items`. Las pistas de componentes que también emitieron un error relevante del alcance aparecen primero. Dentro de cada grupo se conserva el orden de captura. La coincidencia indica qué mensajes conviene investigar. Los errores relevantes incluyen errores y fatales UVM, errores explícitos de herramienta, assertions fallidas, discrepancias registradas y marcadores de fallo. Las evidencias agregadas decisivas están en el resultado funcional o en el contraste UVM. Cada ventana aporta los extremos mínimo y máximo con sus eventos por archivo y base temporal. `raw` reúne tiempos sin unidad declarada y `with_unit` compara tiempos con unidad explícita. En un empate se cita la primera aparición del mínimo y la última del máximo.

### Contexto y señales

`before` y `after` aceptan enteros de 0 a 32 y se recortan a los límites del archivo. La ventana abarca el intervalo completo del evento seleccionado. Cada línea conserva su `line_event_id`, ubicación física y hasta 500 caracteres de texto con `text_truncated` y `decoding_lossy`. Se devuelven hasta diez eventos vecinos que intersectan la ventana, escogidos por cercanía física y presentados en orden de captura. La ventana incluye hasta 100 apariciones de señal, con su total. Los eventos del resumen y del contexto respetan los límites de mensaje y fragmento de la semana 3. Los metadatos de evento se limitan a 500 caracteres por valor, y los mapas de campos y conteos a 20 entradas. `truncated_fields` identifica los campos afectados.

Se reconocen hasta 256 caracteres de ruta jerárquica después de `signal=` o `signal_path=`, también con `:` y comillas simples o dobles opcionales. Ejemplos de sintaxis son `tb.dut.ready`, `/tb/dut/data[3:0]` y `tb.dut.lane[1].valid`. Cada segmento empieza con una letra ASCII o guion bajo. La comparación de rutas distingue mayúsculas y conserva separadores e índices. Los componentes UVM, instancias del simulador y campos de transacción requieren evidencia explícita de señal para aparecer como tal. Las líneas con pérdida de decodificación se omiten del reconocimiento.

Cada aparición aporta archivo de log, línea, columna y `line_event_id`. `event_id` es nulo si la línea no forma parte de un evento semántico. Se conserva el tiempo explícito de la línea o del evento que la contiene. `source_file` y `source_line` citan la ubicación explícita `File: … Line: …` de esa línea o la ubicación fuente registrada en su evento. Indican el lugar de reporte, sin atribuir a ese archivo la declaración de la señal. Los nombres fuente largos tienen marca `source_file_truncated`. Una búsqueda sin evidencia devuelve `data.status: no_observado` en una captura consultable. La paginación conserva el orden de archivo, línea y columna. `next_cursor` se utiliza con el mismo selector y corrida.

## Comandos humanos

El punto de entrada es `python -m semana_4.logs`. Usa `--help` después de cualquier subcomando para ver sus opciones. Los argumentos entre ángulos en la tabla representan valores a sustituir.

| Subcomando | Argumentos principales |
|---|---|
| `ingest <ruta> [<ruta> ...]` | `--allowed-root`, `--encoding`, `--known-truncated` |
| `summary <run_id>` | Filtros opcionales |
| `count <run_id>` | Filtros opcionales |
| `search <run_id>` | Filtros opcionales, `--limit`, `--cursor` |
| `context <run_id> <event_id>` | `--before`, `--after` |
| `signals <run_id>` | `--event-id` o `--signal-path`, además de `--limit` y `--cursor` |

Todos los subcomandos requieren `--storage <directorio>`. `ingest` admite rutas relativas a `--allowed-root`, cuyo valor por defecto es el directorio actual. Los filtros comunes son `--severity`, `--type`, `--test-name`, `--file-id`, `--message-id`, `--text`, `--regex`, `--time-from`, `--time-to` y `--time-unit`. Los filtros, intervalos y límites de búsquedas siguen las reglas de la semana 3. [Contrato de la semana 3](../semana_3/README.md)

Con `--json`, el comando emite una sola respuesta JSON UTF-8 a `stdout`. El analizador de argumentos imprime en `stderr` los errores de sintaxis de comandos. El código de salida es `0` para una respuesta con datos, incluido `partial` con datos, `1` si falta la consulta solicitada o hay un error de lectura o escritura sin datos, y `2` ante entrada inválida. Para saber si la simulación falló, consulta `functional_result.result` en el resumen o el conteo.

## Verificación reproducible

```powershell
python -B -m unittest semana_4.test_consultas semana_3.test_consultas semana_2.test_watchdog
```

La verificación cubre registros funcionales, de robustez y muestras de ambos lotes Vivado. Las capturas de las pruebas automatizadas se generan en directorios temporales.

## Demostración para la revisión de residencia

Ejecuta los comandos desde la raíz del proyecto en PowerShell, con Python 3.10 o superior disponible como `python`. `-B` evita crear cachés de Python. `--storage` indica dónde guardar o buscar la captura y debe conservarse entre consultas de la misma corrida. `--json` hace que la CLI entregue un objeto que PowerShell convierte con `ConvertFrom-Json`. Los identificadores se recuperan de cada respuesta y se mantienen durante esa sesión.

### Consulta inicial y seguimiento

```powershell
$capturas = '.\semana_4\demostracion_local\manual'
$captura = python -B -m semana_4.logs ingest pruebas_funcionales_logs/casos/F01_error_scoreboard.log --storage $capturas --json | ConvertFrom-Json
```

`ingest` lee el caso sintético `F01_error_scoreboard.log`, crea la captura y devuelve `run_id`. `$captura.run_id` permite recuperar la misma instantánea sin volver a leer el registro de entrada. La ruta de entrada se resuelve desde la raíz autorizada, que por defecto es el directorio actual.

```powershell
$resumen = python -B -m semana_4.logs summary $captura.run_id --storage $capturas --json | ConvertFrom-Json
$resumen.test_name
$resumen.data.functional_result | Format-List result, reason_code, reason
$resumen.data.relevant_errors.items | Format-List event_id, log_line_start, message_id, message
```

`summary` es la consulta inicial. Muestra el nombre del test, el motivo de `FAIL` y los eventos que se pueden investigar. Los dos mensajes `UVM_ERROR` `MISMATCH` están en las líneas 5 y 6. Señalan dos bytes del mismo `beat=4`. Cada fila trae un `event_id`, que se puede pasar a la siguiente consulta.

```powershell
$evento = $resumen.data.relevant_errors.items[0].event_id
python -B -m semana_4.logs context $captura.run_id $evento --before 1 --after 2 --storage $capturas
```

`context` usa el `event_id` del primer error y el `run_id` de la captura. La ventana muestra las líneas 4 a 7. En la línea 5, el scoreboard imprime `expected=0xaa` y `observed=0x11` para el byte 0. En la 6 reporta otro byte distinto y en la 7 registra `mismatched_beats=1`. El comando sin `--json` presenta el intervalo directamente en la terminal. La ruta y las líneas citadas permiten verificar la evidencia en el log original.

### Caso con evidencia insuficiente

```powershell
.\semana_4\demostracion.ps1 -Caso Indeterminado
```

El script genera un registro sintético con un inicio `RNTST` y un marcador `TEST PASSED` en la línea 2. Ejecuta `ingest`, `summary` y `context`. La captura legible devuelve `status=ok` y la evaluación funcional devuelve `INDETERMINADO`, con `reason_code=missing_finish_after_success`. La evidencia que falta es un cierre de simulación posterior al marcador de éxito, por ejemplo un `$finish` registrado por la herramienta. Todas las entradas generadas quedan bajo `semana_4/demostracion_local/`.

### Cinco pruebas adicionales

**1. Warning con resultado PASS**

```powershell
.\semana_4\demostracion.ps1 -Caso Warning
```

Usa el caso sintético `N02_pass_con_warning.log`. Después de capturar, `summary` y `count` filtran por `UVM_WARNING` y por el ID `WARMUP`. La prueba comprueba una coincidencia en la línea 5 del log, con `source_line=12`, y un dictamen `PASS` sobre la corrida completa. El marcador de éxito seguido del cierre aporta la evidencia del resultado. La advertencia conserva su valor como pista de investigación.

**2. Referencias explícitas y paginación**

```powershell
.\semana_4\demostracion.ps1 -Caso Senales
```

Genera un registro sintético con `signal=tb.dut.ready` y `signal_path=tb.dut.ready`. `signals --signal-path` encuentra dos apariciones y `--limit 1` obliga a recuperar la segunda con `--cursor`. `signals --event-id` recupera la aparición del evento UVM, a `5 ns` y con `demo_monitor.sv:12` como lugar de reporte. La segunda aparición tiene línea física y carece de evento semántico o tiempo impreso. Consultar la jerarquía del componente `uvm_test_top.env.monitor` como ruta devuelve `no_observado`.

**3. Contexto en un registro real de FPU**

```powershell
.\semana_4\demostracion.ps1 -Caso Fpu
```

Usa `pruebas_archivos_reales_logs/fpu_random_test_seed1.log.txt`. `search --message-id FPU_MONITOR_REQ --limit 1` selecciona la primera solicitud, en la línea 74. `context --before 0 --after 3` muestra las líneas 74 a 77, con solicitudes y respuestas de ambos lados para el valor impreso `TID=2(x)`. El resumen indica `NOT_EVALUATED`, pues hay publicaciones y recepciones disponibles para correlacionar. En esta muestra, `partial` e `INDETERMINADO` se deben a pérdida de decodificación en la captura. Las cuatro líneas de la ventana seleccionada siguen siendo legibles.

**4. Una muestra del lote original de Vivado**

```powershell
.\semana_4\demostracion.ps1 -Caso Vivado
```

Requiere `uvm_projects_vivado/indice_logs.json` y el `xsim.log` de `AbhishekTaur__YAPP-UVM-Verification__testMaster_test`. El script toma del índice la ruta y el SHA-256 esperado, y comprueba el hash de los bytes capturados. Busca `RNTST`, localiza `mytest` en la línea 48 y muestra las líneas 47 a 49. La línea 49 tiene `decoding_lossy=true`. La etiqueta `PASS` del ejecutor y el dictamen funcional `INDETERMINADO` del agente se muestran por separado. El agente registra `incomplete_capture` porque hay bytes que no pudieron recuperarse.

**5. Una muestra del lote de variantes de Vivado**

```powershell
.\semana_4\demostracion.ps1 -Caso VivadoVariantes
```

Requiere `uvm_projects_vivado_variants/indice_logs.json` y el `xsim.log` de `AbhishekTaur__YAPP-UVM-Verificatio__testMaster_test`. Repite la comprobación en una segunda colección. `RNTST` queda en la línea 49, entre dos líneas con pérdida de decodificación. El SHA-256 coincide con el índice y el motivo del dictamen vuelve a ser `incomplete_capture`. La prueba muestra que el evento y su ubicación física se conservan aunque la captura sea parcial.

Los lotes se buscan en la carpeta hermana `Archivos-adicionales-residencia`. Si están en otra ubicación, pasa `-DatosExternos` con la ruta absoluta a la carpeta que contiene ambos lotes, o configura `RCA_DATOS_EXTERNOS`. El script usa rutas extendidas de Windows para leer los `xsim.log` largos. Cada invocación conserva sus capturas en un subdirectorio exclusivo de `semana_4/demostracion_local/`.

```powershell
.\semana_4\demostracion.ps1 -Caso Todo
```

Ejecuta la demostración principal, el caso indeterminado y las cinco pruebas en una sesión. Cada bloque comprueba la evidencia esperada y muestra `Comprobaciones aprobadas` cuando termina. Un fallo de comprobación detiene la ejecución con el criterio y los valores observados. Para ejecutar solo el primer flujo, usa `-Caso Principal`.
