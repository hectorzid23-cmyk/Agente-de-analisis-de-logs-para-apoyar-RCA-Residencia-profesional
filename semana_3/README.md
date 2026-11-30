# Semana 3 · Parser y consultas factuales

## Uso desde Python

Ejecuta Python 3.10 o superior desde la raíz del proyecto. La API usa la biblioteca estándar y lee las capturas JSONL generadas por `ingest_log`.

```python
import json
from tempfile import TemporaryDirectory

from semana_2.ingestion import ingest_log
from semana_3.consultas import RunIndex

with TemporaryDirectory(dir="semana_3") as storage:
    capture = ingest_log(
        "pruebas_funcionales_logs/casos/F01_error_scoreboard.log",
        allowed_root=".",
        storage=storage,
    )
    index = RunIndex(capture["run_id"], storage=storage)
    filters = {"severity": "UVM_ERROR"}
    counts = index.count_events(filters)
    first = index.search_events(filters, limit=1)
    cursor = first["data"]["next_cursor"]
    second = index.search_events(filters, limit=1, cursor=cursor)
    for response in (counts, first, second):
        print(json.dumps(response, ensure_ascii=False, indent=2))
```

El ejemplo devuelve dos mensajes `UVM_ERROR` en las líneas 5 y 6, y un resultado funcional `FAIL`. Cada mensaje corresponde a un byte distinto del mismo beat según el texto del log. La API cuenta mensajes.

También se pueden usar `count_events(run_id, filters=None, *, storage)` y `search_events(run_id, filters=None, limit=20, cursor=None, *, storage)` como funciones independientes. Cada función reconstruye el índice al abrir la captura. Una instancia de `RunIndex` permite reutilizarlo para varias consultas.

## Contrato JSON de la API

Cada respuesta incluye `schema_version` (`1.0` del contrato de consulta), `run_id`, `test_name`, `status`, `query`, `data`, `warnings` y `provenance`. La versión de captura de semana 2 es independiente. El índice reutiliza su manifiesto y registros físicos, incluidas capturas anteriores que carecen de los campos semánticos añadidos durante la semana 2.

| Campo | Contenido |
|---|---|
| `status` | `ok` o `partial` según la captura. Una captura ilegible o dañada devuelve `partial`, advertencia y `data: null`. Una corrida ausente devuelve `not_found`, y una consulta inválida devuelve `invalid_input`. |
| `query` | Operación y filtros aplicados. La búsqueda añade el límite y cursor recibidos. |
| `data` en `count_events` | `total_matches`, desglose por severidad UVM, eventos sin severidad UVM, desglose por tipo y por test. Incluye `uvm_summary` y `functional_result` con alcance de corrida completa. |
| `data` en `search_events` | `total_matches`, lista `events` y `next_cursor`. Un cursor nulo señala la última página. |
| `provenance` | Archivos capturados con identificador, ruta local relativa, codificación, hash SHA-256 y nombres de la copia binaria y del JSONL de líneas. |

Un evento tiene un `event_id` estable con forma `E:<run_id>:<file_id>:<línea inicial>`, su `line_event_id` de semana 2, intervalo inclusivo, fragmento original, mensaje normalizado, tipos, severidad UVM si existe, identificador de mensaje, componente, test, seed y tiempo cuando hay evidencia. Los campos HDL se conservan tal como aparecen impresos. La búsqueda acota el fragmento a 500 caracteres y el mensaje a 2 000, con indicadores de recorte. El intervalo completo se verifica en el JSONL, usando el `file_id` del manifiesto. Un evento se cuenta una vez en el total y puede contribuir a varios tipos, por ejemplo `uvm_message`, `warning` y `watchdog`.

### Filtros

Los filtros se combinan con **Y**. `severity`, `type`, `test_name`, `file_id` y `message_id` comparan valores exactos. `{"message_id": ""}` selecciona mensajes con un ID UVM vacío impreso como `[]`. Algunos tipos consultables son `test_start`, `test_pass`, `test_fail`, `finish`, `assertion`, `warning`, `watchdog`, `monitor_message`, `monitor_publish`, `scoreboard_message`, `scoreboard_receive`, `scoreboard_summary`, `scoreboard_mismatch` y `tool_error`.

- `text` busca un literal y `regex` busca un patrón sobre los primeros 2 000 caracteres del mensaje normalizado. Ambos ignoran mayúsculas. La expresión admite hasta 80 caracteres, literales, punto, anclas, clases escapadas como `\d` y hasta un cuantificador simple `?`, `*` o `+`.
- `time_from` y `time_to` definen límites inclusivos en notación decimal fija. Se requiere `time_unit`: `raw` para valores que se imprimieron sin unidad, o `fs`, `ps`, `ns`, `us`, `ms`, `s` para tiempos con unidad explícita y conversión decimal. Un tiempo ausente queda fuera de las consultas con intervalo. El encabezado `@ 75000` conserva el valor literal y una unidad nula.
- La búsqueda ordena por archivo en el orden de ingestión y línea física inicial. El límite predeterminado es 20 y el máximo es 100. Usa el cursor devuelto con la misma corrida y los mismos filtros.

### Cobertura de formatos

- UVM con prefijo de transcript opcional, encabezados con o sin archivo/línea, y etiquetas de test y severidad. Se conserva la evidencia de `UVM_WARNING` y `UVM_WATCHDOG` con sus severidades originales. El manifiesto de ingestión mantiene las ventanas para las pistas en `data.diagnostic_clues`. La semilla se registra cuando hay una única opción explícita `-sv_seed` o `ntb_random_seed`.
- Marcadores `TEST PASSED`, `TEST FAILED`, `[RESULT] SUCCESS`, cierres, assertions y diagnósticos nativos de simulación. Los bloques reconocidos de resultado AXI4, resumen AXI4 y diagnóstico nativo retienen sus líneas de continuación. Las líneas con pérdida de decodificación interrumpen los bloques.
- Publicaciones `MON_PUBLISH` y recepciones `SCB_RECEIVE` de los sintéticos. En FPU, `FPU_MONITOR_REQ/RSP` y `FPU_SB_REQ/RSP` identifican rol y canal. El objeto `transaction` conserva identificador, canal, interfaz, sentido y campos `clave=valor` cuando se imprimieron. Los valores conservan su representación original, como `2(x)`, `0x2a` y `FMUL`.
- Mensajes generales del monitor y del scoreboard, con `observed_fields` si contienen claves reconocibles. El componente emisor y el archivo HDL tienen prioridad sobre el ID para identificar su rol. El parser también conserva discrepancias y resúmenes agregados del scoreboard. Las etiquetas específicas de publicación y recepción requieren los identificadores descritos arriba.

### Conciliación del resumen UVM

Las cuatro filas de severidad del `UVM Report Summary` se guardan como evidencia agregada. Los conteos principales se obtienen de los mensajes individuales reconocidos. Para contrastar un resumen se toman los mensajes anteriores en ese archivo y se omite del contraste el anuncio inmediatamente anterior `[UVM/REPORT/SERVER]` de severidad INFO. Ese anuncio sigue siendo consultable en los conteos individuales.

`matched` indica igualdad, `discrepancy` registra los deltas por severidad y `ambiguous` indica repetición de filas o bloques, filas faltantes, interrupción o mensajes UVM posteriores al resumen. La respuesta informa cuántos resúmenes hay y devuelve el detalle de hasta diez. Las filas sueltas se señalan con `unscoped_uvm_counts`. Los agregados tienen ruta e intervalo y se comparan siempre sobre la corrida entera, incluso en consultas filtradas. [Accellera, guía de UVM 1.2](https://www.accellera.org/images/downloads/standards/uvm/uvm_users_guide_1.2.pdf)

### Resultado funcional

El campo `functional_result` contiene `result`, `reason_code`, el total de evidencias de la decisión y hasta cinco referencias. Los códigos de motivo indican el criterio aplicado o la evidencia que falta.

| Resultado | Criterio |
|---|---|
| `FAIL` | Un `UVM_ERROR`, `UVM_FATAL`, una discrepancia explícita del scoreboard con severidad INFO, un total UVM positivo con fila identificada o un error inequívoco de herramienta prevalecen aunque la captura sea parcial. Un marcador de prueba fallida también basta si carece de un marcador de éxito contradictorio. El caso de lanzamiento documentado por licencia se trata como prueba sin ejecutar. |
| `PASS` | Un marcador explícito de éxito seguido de un cierre en el mismo archivo, captura completa y sin incertidumbre que afecte al resultado. Los warnings por sí solos permiten PASS. |
| `INDETERMINADO` | Falta un marcador de éxito o el cierre posterior, hay recorte o pérdida de decodificación, conflicto de metadatos, marcadores de test contradictorios, alcance ambiguo o la simulación no inició. Para una assertion externa a UVM se requiere revisión de RCA, aunque conste un marcador de éxito. Un agregado de herramienta positivo del mismo archivo se evalúa junto a la assertion si es la única señal adicional. |

Los conteos por rol y el resultado funcional tienen alcances distintos. Para aceptar una prueba que exige demostrar la correspondencia de transacciones se necesita, además, evidencia de esa comprobación.

## Verificación reproducible

```powershell
python -B -m unittest semana_3.test_consultas -v
python -B -m semana_3.validar_vivado
```

La primera orden usa fichas de la semana 1, los 43 casos de robustez, diez escenarios funcionales y el registro FPU. La segunda recorre los índices de ambos lotes Vivado y descubre las demás salidas de herramienta con extensiones reconocidas. Compara conteos con un lector independiente de encabezados, valida los intervalos consultados y comprueba los hashes de los logs antes y después. Los lotes se abren en lectura. `RCA_DATOS_EXTERNOS` permite indicar otra ubicación para la carpeta hermana. La validación crea capturas temporales y guarda los resultados. [Informe de validación](informe_validacion.md) · [Resultados en JSON](resultados_vivado.json)
