# Semana 5 · Correlación y grupos de eventos

La correlación comprueba el tramo monitor → scoreboard con los mensajes registrados en una captura. La agrupación reúne eventos con evidencia compartida y explica por qué conviene revisarlos juntos. Los dictámenes de transporte y los grupos se consultan por separado del resultado funcional de la simulación.

## Consultas

Desde Python, importa `correlate_monitor_scoreboard` y `group_related_events` de `semana_5.consultas`. Ambas funciones reciben `run_id`, `filters=None` y los argumentos nombrados `storage`, `limit=20` y `cursor=None`. `semana_5.consultas.RunIndex` permite consultar varias veces la misma captura. La respuesta conserva el sobre común con `status`, `warnings` y `provenance`. Los detalles tienen `total_matches` y `next_cursor`. Usa el cursor con la misma operación, corrida y filtros. El máximo por página es 100.

### Correlación monitor → scoreboard

La consulta distingue publicaciones y recepciones explícitas. Busca una clave de transporte dentro del mismo archivo y tramo de ejecución. Los mensajes genéricos de monitor o scoreboard y los resúmenes agregados sirven como contexto de la corrida. Para cada coincidencia conserva los eventos de ambos extremos, el motivo de clasificación y los valores impresos de los campos que difieren.

- `MON_PUBLISH`/`SCB_RECEIVE` comparan `data` y los campos opcionales de dirección y control que imprima el formato: `address`/`addr`, `strb`, `resp`, `size`, `length`/`len`, `last`, `burst` y `byte_enable`/`byte_en`.
- FPU compara `OP`, `OP_A`, `OP_B`, `IMM`, `FMT` y `RM` para solicitudes, y `RESULT` y `EXCEPTION` para respuestas. Solicitudes y respuestas tienen canales distintos.

| Estado global | Evidencia |
| --- | --- |
| `DIVERGENCE` | Al menos un campo distinto, un duplicado inequívoco o una recepción inesperada confirmada. |
| `LOSS` | Al menos una publicación sin recepción confirmada y sin divergencia de mayor prioridad. |
| `MATCH` | Todos los pares se pudieron comprobar y el registro del tramo está cerrado. |
| `NOT_OBSERVABLE` | La evidencia disponible es insuficiente para establecer uno de los estados anteriores. Los detalles pueden contener pares observados. |

El detalle distingue `matched`, `field_mismatch`, `missing_at_scoreboard`, `unexpected_at_scoreboard`, `duplicate` y `ambiguous`. Los TID reutilizados sin una ocurrencia que los distinga se reportan como ambiguos. Un inicio de test o marcador reconocido de reset o flush abre una época nueva. La clave conserva la época y el segmento de transporte impreso, cuando consta.

Para confirmar una ausencia se requiere una captura íntegra, mensajes de ambos lados en ese tramo y un `TRANSPORT_CLOSED` posterior que cubra el canal y los calificadores informados. Una contraparte de identidad incompleta que podría corresponder al registro lo deja ambiguo. El estado y los conteos globales se calculan sobre la corrida completa. Los filtros seleccionan detalles después de emparejar y conservan ambos extremos de cada registro seleccionado.

### Grupos candidatos

Los filtros seleccionan los errores, fatales, assertions y warnings que sirven de punto de partida. El grupo conserva los demás miembros respaldados por la regla que lo creó. La coincidencia de señal exige una ruta explícita según el contrato de la semana 4. Una assertion compartida exige nombre y ubicación verificables. Para la coincidencia de ID de mensaje y componente se admite una separación de hasta 10 ns dentro de la misma época cuando los tiempos llevan unidad. Dos valores sin unidad deben ser iguales. La cercanía temporal por sí sola no alcanza para crear un grupo.

Cada grupo devuelve la regla, la evidencia, el motivo de su calificación de confianza, `member_total` y hasta diez miembros. Una relación de transporte puede mostrar el orden publicación → recepción cuando los roles, la identidad y la secuencia están respaldados. Si un reporte `TRANSPORT_MISMATCH` aporta los valores del único par compatible y pertenece a la misma época, se incluye como evidencia. Los eventos sin una relación demostrable se cuentan por separado y tienen una muestra de referencias. Los grupos son pistas para investigar la evidencia registrada. La causa raíz se determina durante el análisis.

## Ejecución desde PowerShell

Desde la raíz del proyecto, con Python 3.10 o superior disponible como `python`, captura el caso sintético de alteración de datos y consulta esa misma corrida.

```powershell
$capturas = Join-Path ([System.IO.Path]::GetTempPath()) ('rca-semana5-' + [guid]::NewGuid().ToString('N'))
$captura = python -B -m semana_4.logs ingest pruebas_funcionales_logs/casos/F04_transporte_dato_alterado.log --storage $capturas --json | ConvertFrom-Json
python -B -m semana_4.logs correlate $captura.run_id --storage $capturas
python -B -m semana_4.logs group $captura.run_id --storage $capturas --json
```

`correlate` muestra el dictamen de transporte, los extremos y la diferencia del campo `data`. `group` devuelve los grupos candidatos con su justificación. Ambas órdenes admiten los filtros de `search`, `--limit`, `--cursor` y `--json`. Un resultado de transporte `LOSS`, `DIVERGENCE` o `NOT_OBSERVABLE` puede acompañar una consulta exitosa. Usa `status` del sobre para evaluar la operación y `data.status` para el dictamen de transporte.

## Evaluación reproducible

```powershell
python -B -m unittest semana_5.test_consultas semana_4.test_consultas semana_3.test_consultas semana_2.test_watchdog semana_2.test_ingestion.IngestionTests -v
python -B -m semana_5.evaluar
```

El evaluador usa las ventanas de `anotaciones.json` fijadas antes de consultar el algoritmo. Contrasta por separado los estados de transporte y sus registros por línea, los grupos de las ventanas evaluables y las relaciones históricas seleccionadas en semana 1. La precisión exacta de grupos divide los grupos con miembros idénticos a los anotados entre los grupos propuestos en las ventanas evaluables. El informe detalla coincidencias parciales, grupos no respaldados por la anotación y relaciones omitidas. Las fichas históricas tienen cobertura selectiva y se presentan por separado.

Los dos lotes Vivado se buscan en la carpeta hermana `Archivos-adicionales-residencia`. Si están en otro lugar, configura `RCA_DATOS_EXTERNOS` con la ruta a la carpeta que los contiene. Las pruebas usan los registros en solo lectura y guardan las capturas en directorios temporales. El evaluador escribe [el informe JSON](informe_evaluacion.json). Usa `--output` para guardarlo en otra ruta.

### Resultados observados

- Correlación acertó **11 de 11 estados globales** y **20 de 20 clasificaciones** con sus referencias por lado. Se verificaron 38 referencias de transporte.
- Agrupación obtuvo **8 de 8 grupos exactos** en cuatro ventanas acotadas. La precisión y la exhaustividad en esas ventanas fueron 8/8. En las cinco fichas históricas, las siete relaciones selectivas dieron una coincidencia parcial, dos omisiones y cuatro casos sin evento de partida elegible para las reglas actuales.
- En ambos lotes Vivado se comprobó el estado `NOT_OBSERVABLE` y se verificaron siete referencias `UVM_ERROR` por muestra contra sus registros originales.

Durante la primera ronda se corrigió una comparación de la prueba que mezclaba la ventana AXI4 anotada con la corrida completa. La segunda ronda corrigió la asociación de reportes de transporte e IDs repetidos a través de `RESET`. El Evaluador fijó las anotaciones antes de la primera ronda y las conservó durante ambas. El informe permite revisar el alcance y los casos individuales.
