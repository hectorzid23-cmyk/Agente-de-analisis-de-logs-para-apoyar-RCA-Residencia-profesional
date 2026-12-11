# Semana 6 · Comparación de corridas e instrumentación

Esta entrega parcial comprende dos consultas sobre capturas locales. Quedan pendientes la evaluación del modelo pequeño, la decisión sobre su uso y la demostración del ciclo completo.

## Uso desde PowerShell

Ejecuta las órdenes desde la raíz del proyecto con Python 3.10 o superior. Si ya tienes dos capturas en el mismo directorio, puedes reutilizar sus identificadores. Para comprobar la interfaz con los casos sintéticos del repositorio, prepara las entradas así.

```powershell
$capturas = Join-Path ([System.IO.Path]::GetTempPath()) ('rca-s6-' + [guid]::NewGuid().ToString('N'))
$base = python -B -m semana_4.logs ingest pruebas_funcionales_logs/casos/F04_transporte_dato_alterado.log --storage $capturas --json | ConvertFrom-Json
$nueva = python -B -m semana_4.logs ingest pruebas_funcionales_logs/casos/N03_pass_transporte_match.log --storage $capturas --json | ConvertFrom-Json
$busqueda = python -B -m semana_4.logs search $base.run_id --message-id TRANSPORT_MISMATCH --storage $capturas --json | ConvertFrom-Json
$evento = $busqueda.data.events[0].event_id
```

Las dos capturas permiten comprobar el manejo de diferencias. Son casos independientes y no demuestran el efecto de una intervención. La búsqueda recupera el identificador de un evento de la base.

```powershell
python -B -m semana_4.logs compare $base.run_id $nueva.run_id --storage $capturas
python -B -m semana_4.logs suggest $base.run_id $evento --question "¿Qué datos conviene registrar en el monitor y el scoreboard?" --storage $capturas
```

Agrega `--json` a cualquiera de las dos consultas para recibir la respuesta de Python con `status`, `warnings`, `query`, `provenance` y `data`. Una consulta exitosa puede describir una simulación fallida o una correlación indeterminada.

## Comparación

Importa `compare_runs(base_run_id, new_run_id, filters=None, *, storage, limit=20, cursor=None)` de `semana_6.consultas`. La respuesta identifica la corrida nueva en `run_id` y ambas en `query`. Revisa `data.base` y `data.new` para comparar test, semilla, estado de captura, resultado funcional y correlación de transporte. Los dos últimos corresponden a las corridas completas.

| Clasificación | Interpretación |
| --- | --- |
| `persistent` | Un par identificable conserva el contenido observado. |
| `changed` | El par tiene diferencias de severidad, tipo, mensaje o campos impresos. |
| `new` | Solo hay evidencia en la corrida nueva. |
| `disappeared` | Solo hay evidencia en la base. |
| `ambiguous` | Falta identidad o hay varios emparejamientos posibles. |

Dentro de una misma captura se conserva el identificador del evento. Entre capturas se usan las claves de transporte, las rutas explícitas de señal, el ID de mensaje y su emisor, la ubicación fuente o el texto normalizado según el formato. La línea física del log y el tiempo de simulación pueden desplazarse. Cada registro expone su regla en `matching_rule` y conserva hasta diez referencias por lado, con los totales en `before_total` y `after_total`. Consulta `data.matching_rules` para interpretar las reglas.

Los filtros de `search` seleccionan un registro cuando cualquiera de sus lados coincide. Así, al buscar errores se puede ver el aviso previo que cambió de severidad. `data.counts` cuenta registros clasificados, mientras que `data.count_deltas` resta los conteos filtrados de la base a los de la nueva por separado. Un registro ambiguo puede abarcar varios eventos. Para avanzar, pasa `data.next_cursor` a `--cursor` con las mismas corridas en el mismo orden y los mismos filtros. El máximo de `--limit` es 100.

Revisa las advertencias de captura parcial y de cambios de test o semilla antes de interpretar una ausencia. Un evento que deja de imprimirse puede deberse a un cambio de visibilidad. Su ausencia por sí sola no demuestra que se corrigió la falla.

## Instrumentación

Importa `suggest_instrumentation(run_id, event_id, question, *, storage)` de `semana_6.consultas`. Usa un evento de esa corrida y una pregunta de 1 a 500 caracteres con contenido. La consulta aplica reglas locales al evento, su contexto y la evidencia disponible de transporte. Puede recomendar registrar publicaciones y recepciones, identificadores y datos, contexto de una assertion o warning, rutas de señales y marcadores de cierre.

Cada elemento de `data.suggestions` indica la evidencia que falta, dónde registrarla, la acción propuesta, su justificación y referencias verificables. La pregunta orienta la prioridad. Las sugerencias requieren revisión humana. La consulta deja intacto el banco de pruebas y no inicia simulaciones.

## Muestras y verificación

El [manifiesto](../pruebas_archivos_reales_logs/manifest_vivado.json) relaciona cada copia con su lote y ruta original. `source_path` es relativo al lote y `local_path` es relativo al directorio del manifiesto. Se eligieron 60 archivos de simulación `xsim.log` con bases y huellas SHA-256 distintas, sin recorte declarado. Las variantes incluyen seis casos de cada nivel UVM LOW, MEDIUM, HIGH, FULL y DEBUG.

| Carpeta | PASS | UVM_ERROR | NO_SUMMARY | TIMEOUT |
| --- | ---: | ---: | ---: | ---: |
| [Original](../pruebas_archivos_reales_logs/vivado_original/) | 18 | 8 | 3 | 1 |
| [Variantes](../pruebas_archivos_reales_logs/vivado_variantes/) | 17 | 8 | 2 | 3 |

Los estados proceden de los índices de Vivado. El analizador calcula su propio resultado funcional con las reglas del proyecto. La selección busca diversidad y no representa las proporciones de los lotes completos.

La etiqueta de lote `UVM_ERROR` también puede incluir fallos fatales. Por ejemplo, [la variante MPSoC-DV](../pruebas_archivos_reales_logs/vivado_variantes/PacoReinaCampo__MPSoC-DV__pheral_uvm_testbench_UVM_ERROR_UVM_HIGH.log) contiene el evento `UVM_FATAL` con ID `INVTST` y un conteo de cero para `UVM_ERROR`. Usa la severidad del evento al filtrar.

Con la codificación predeterminada, 59 de las 60 copias producen `partial` porque contienen bytes incompatibles con UTF-8 en una ruta de Vivado. En las líneas afectadas, `decoding_lossy` indica que hubo sustituciones al leer el texto. Las copias conservan los bytes originales y las 60 permiten consultar eventos. Los índices no especifican una codificación alternativa.

```powershell
python -B -m unittest semana_6.test_consultas
```

Las pruebas cubren las dos consultas, la salida humana y JSON, y la lectura e integridad de las copias. Para contrastarlas con los originales se buscan ambos índices en la carpeta hermana `Archivos-adicionales-residencia`. Si está en otra ubicación, define `$env:RCA_DATOS_EXTERNOS` con la ruta que contiene los dos lotes. Si falta un índice, se omite esa comprobación externa.
