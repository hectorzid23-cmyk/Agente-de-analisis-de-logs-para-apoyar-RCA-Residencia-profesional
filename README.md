# Agente de análisis de logs de simulación para apoyar RCA

Proyecto de residencia profesional para recuperar evidencia trazable de simulaciones y regresiones de verificación digital. El prototipo ingiere logs, organiza los eventos y responde consultas con referencias al archivo y a las líneas originales. La evidencia sirve de punto de partida para que una persona u otra herramienta investigue la causa raíz (RCA).

## Estado del proyecto

El repositorio incluye las semanas 1 a 5 y una entrega parcial de la **semana 6**.

- **Ingestión y consultas:** captura de logs, análisis de mensajes UVM, assertions y marcadores de prueba, conteo y búsqueda paginada.
- **Resumen y contexto:** resultado funcional, advertencias, errores relevantes, ventanas de tiempo, líneas vecinas y referencias explícitas a señales.
- **Correlación y agrupación:** contraste de publicaciones del monitor con recepciones del scoreboard, y grupos candidatos de eventos con evidencia compartida. Una captura incompleta o un identificador reutilizado sin evidencia para distinguir sus ocurrencias puede dejar la correlación sin resolver.
- **Comparación e instrumentación.** `compare` contrasta la evidencia de dos corridas y `suggest` propone qué registrar para investigar un evento.

El éxito de una consulta, el resultado funcional de la simulación y el estado del transporte se interpretan por separado. Una consulta exitosa puede devolver `FAIL` o `INDETERMINADO`. Los grupos candidatos orientan la investigación; no determinan por sí solos la causa raíz.

## Inicio rápido

Requiere **Python 3.10 o superior**. La API y la CLI usan la biblioteca estándar. Desde la raíz del repositorio, ejecuta en PowerShell:

```powershell
$capturas = Join-Path ([System.IO.Path]::GetTempPath()) ('rca-demo-' + [guid]::NewGuid().ToString('N'))
$captura = python -B -m semana_4.logs ingest pruebas_funcionales_logs/casos/F04_transporte_dato_alterado.log --storage $capturas --json | ConvertFrom-Json
python -B -m semana_4.logs summary $captura.run_id --storage $capturas
python -B -m semana_4.logs correlate $captura.run_id --storage $capturas
python -B -m semana_4.logs group $captura.run_id --storage $capturas --json
```

El caso sintético está incluido en el repositorio. `summary` resume la corrida, `correlate` muestra la divergencia en el campo `data` y `group` devuelve los grupos candidatos con su justificación. Conserva el mismo `run_id` y directorio de captura para consultar la corrida. Usa `python -m semana_4.logs --help` para ver los subcomandos disponibles.

Para reproducir las demostraciones de contexto de un error de scoreboard y de resultado indeterminado, ejecuta:

```powershell
./semana_4/demostracion.ps1 -Caso Principal
./semana_4/demostracion.ps1 -Caso Indeterminado
```

## Estructura

| Ruta | Contenido |
| --- | --- |
| [`semana_1/`](semana_1/) | Guía de etiquetado, fichas de referencia y logs fuente. |
| [`semana_2/`](semana_2/) | Ingestión, esquemas JSON, ejemplos y pruebas. |
| [`semana_3/`](semana_3/README.md) | Parser, índice, consultas de conteo y búsqueda, y política de resultado funcional. |
| [`semana_4/`](semana_4/README.md) | Resumen, contexto, referencias de señales y CLI compartida. |
| [`semana_5/`](semana_5/README.md) | Correlación monitor–scoreboard, agrupación, anotaciones y evaluación. |
| [`semana_6/`](semana_6/README.md) | Comparación de corridas y sugerencias de instrumentación con evidencia. |
| [`pruebas_funcionales_logs/`](pruebas_funcionales_logs/), [`pruebas_robustez_logs/`](pruebas_robustez_logs/), [`pruebas_archivos_reales_logs/`](pruebas_archivos_reales_logs/) | Casos funcionales, entradas de robustez y muestras de registros reales. |

## Pruebas y evaluación

```powershell
python -B -m unittest semana_6.test_consultas semana_5.test_consultas semana_4.test_consultas semana_3.test_consultas semana_2.test_watchdog semana_2.test_ingestion.IngestionTests -v
```

La [validación de la semana 3](semana_3/informe_validacion.md) documenta las comprobaciones sobre 4 296 archivos Vivado y las diferencias respecto a los resultados del ejecutor. En los casos anotados de la [evaluación de la semana 5](semana_5/informe_evaluacion.json), coincidieron 11 de 11 estados globales de transporte y 20 de 20 clasificaciones. En cuatro ventanas acotadas se recuperaron 8 de 8 grupos exactos. Estos resultados corresponden a los casos evaluados; las omisiones y las coincidencias parciales de las fichas históricas se documentan por separado.

### Datos externos de Vivado

El repositorio incluye [30 muestras de cada lote](pruebas_archivos_reales_logs/manifest_vivado.json). El evaluador de la semana 5 y la prueba de integridad externa de la semana 6 buscan las colecciones completas `uvm_projects_vivado` y `uvm_projects_vivado_variants` en la carpeta hermana `../Archivos-adicionales-residencia/`. Si están en otra ubicación, configura `RCA_DATOS_EXTERNOS` con la ruta a la carpeta que contiene esos dos lotes. El inicio rápido funciona sin esas colecciones.
