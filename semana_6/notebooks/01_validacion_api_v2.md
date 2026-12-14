# Ficha técnica: validación de la API de consultas RCA (v2)

**Notebook:** `01_validacion_api_v2.ipynb`, en `semana_6/notebooks/`.
**Revisión de la API y los logs:** `f063f265e311a697d5664da86af9b32add788e97`.
**Alcance:** primer notebook de la semana 6; validación determinista con tres logs sintéticos. No carga modelos, no usa la caché de Drive ni requiere GPU.

## Propósito

Verificar en Colab que una consulta de instrumentación funciona de principio a fin: ingerir el log, encontrar un evento, pasar su identificador real a la API, recuperar una sugerencia y contrastar las citas con el registro original. Se usa la misma pregunta en las tres corridas: **¿Cómo comparar los datos del monitor y el scoreboard?** Las salidas JSON sirven como referencias para una futura evaluación del contextualizador, no como resultados de un modelo de IA.

## Qué cambió de la primera versión a v2

- **De uno a tres escenarios.** Se conservó F04 como control de divergencia y se añadieron N03 (pares coincidentes) y F01 (errores del scoreboard sin trazas de transporte). La preparación recupera los tres logs y los módulos Python necesarios de una revisión fija, mediante una copia dispersa con historial superficial o una copia Git limpia en la misma revisión.
- **Consultas y comprobaciones reutilizables.** Las funciones auxiliares de v2 ingieren cada caso en una captura separada, comprueban el estado y los conteos de búsqueda, contrastan los eventos con el log y reutilizan la consulta de instrumentación. F04 conserva su comprobación explícita de las citas y añade aserciones para `DIVERGENCE` y `field_mismatch=1`.
- **Criterios propios por caso.** N03 comprueba dos publicaciones y dos recepciones, ausencia de `TRANSPORT_MISMATCH` y dos pares coincidentes. F01 verifica los dos mensajes `MISMATCH`, la ausencia de trazas en ambos extremos y las sugerencias para instrumentarlos. La pregunta no cambia; sí cambia el evento al que se dirige.
- **Una referencia descargable por caso.** En lugar de generar solo la referencia de F04, v2 escribe `referencia_<caso>_<run_id>.json` después de superar las comprobaciones de cada caso. Incluye revisión, versión de Python, ruta relativa, corrida, búsqueda, respuesta de instrumentación, líneas contrastadas y, cuando procede, búsquedas adicionales. La última celda permite descargar F04, N03 o F01 sin repetir las consultas; se entrega con `Ninguno` como opción inicial.

## Implementación y trazabilidad

El flujo usa `ingest_log` (semana 2), `search_events` (semana 3) y `suggest_instrumentation` (semana 6). Los resultados se comprueban contra los identificadores de corrida, evento y archivo; las citas de F04 se contrastan con sus rangos físicos y con los valores impresos. En N03 y F01 se contrastan los eventos recuperados contra las líneas físicas y los campos esperados. Una referencia a una línea de SystemVerilog (por ejemplo, `fixture_checker.sv(60)`) no es la línea física del log.

## Resultados verificados

| Caso | Consulta y evidencia física | Resultado de transporte |
| --- | --- | --- |
| [F04: dato alterado](../../pruebas_funcionales_logs/casos/F04_transporte_dato_alterado.log#L5-L7) | Un `UVM_ERROR` con ID `TRANSPORT_MISMATCH` en la línea 7. Para `tid=17`, el monitor publica `0x2a` (línea 5) y el scoreboard recibe `0x2b` (línea 6). La sugerencia `transaction_payload` cita ambas observaciones y el diagnóstico. | `DIVERGENCE`, un campo discrepante (`field_mismatch=1`). El punto exacto del cambio no queda establecido. |
| [N03: datos coincidentes](../../pruebas_funcionales_logs/casos/N03_pass_transporte_match.log#L5-L8) | Dos publicaciones y dos recepciones, sin `TRANSPORT_MISMATCH`. `tid=17` conserva `0x2a` (líneas 5–6) y `tid=18` conserva `0x7f` (líneas 7–8). Se consulta la recepción de `tid=17` (línea 6), cuya sugerencia cita las líneas 5 y 6. | `MATCH`, dos pares coincidentes. Es un resultado del tramo observado, no un veredicto funcional del DUT. |
| [F01: transporte no observable](../../pruebas_funcionales_logs/casos/F01_error_scoreboard.log#L5-L7) | Dos `UVM_ERROR` con ID `MISMATCH` en un mismo beat: esperado/observado `0xaa/0x11` (línea 5) y `0xbb/0x22` (línea 6). Cero `MON_PUBLISH` y cero `SCB_RECEIVE`. Al consultar la línea 5, la API propone añadir ambos registros. | `NOT_OBSERVABLE` (`missing_both_sides`). Los errores del scoreboard son observables; la causa y el transporte no se pueden reconstruir con este log. |

**Comprobación en Colab.** Las salidas guardadas de v2 (Python 3.13.18) registraron los tres resultados y la generación de las tres referencias. Se contrastaron los JSON descargados de N03 y F01 y, por separado, el JSON de F04 de la primera ejecución (v1). En cada JSON revisado, las líneas citadas y el SHA-256 de procedencia coinciden con el log de la revisión fijada. La corrida F04 de v2 es distinta de la de v1. La advertencia `time_unit_unreported` indica que los tiempos impresos carecen de unidad explícita; no invalida la comparación de datos ni las líneas citadas.

**Reproducción local en CPU.** Se validó el formato del archivo y se ejecutaron sus ocho celdas de código en orden, con Python 3.13.9, una copia Git temporal limpia y la descarga de Colab desactivada. Pasaron las comprobaciones de F04, N03 y F01. Se generaron tres JSON y se confirmó el SHA-256 de procedencia contra cada log. La copia del proyecto conserva las salidas vacías; la copia ejecutada en Colab solo difiere en metadatos/salidas y en que el selector quedó en F01.

## Cómo reproducir y qué queda fuera

1. Abrir el notebook en una sesión nueva de Colab con Python 3.10 o posterior, Git y acceso de lectura al repositorio. Usar `REPO_EXISTENTE` solo si se dispone de una copia limpia de la revisión indicada.
2. Ejecutar las celdas en orden. Verificar la revisión, los tres resultados y la generación de las referencias.
3. Seleccionar un caso en la última celda y descargar su JSON antes de cerrar la sesión. Repetir para los otros casos.

Las comprobaciones validan recuperación de evidencia e instrumentación sugerida. No modifican el testbench, no ejecutan simulaciones, no prueban causalidad y no comparan modelos. El estado de la consulta (`ok` en las consultas comprobadas) y el de correlación son campos distintos.
