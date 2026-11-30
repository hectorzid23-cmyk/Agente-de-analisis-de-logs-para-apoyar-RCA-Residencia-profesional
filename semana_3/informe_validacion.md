# Validación de desarrollo · Semana 3

## Casos con referencia

Se aprobaron 32 métodos de prueba en conjunto, 12 de la API de la semana 3 y 20 de regresión de la ingestión y las pistas de la semana 2.

| Material | Comprobación |
|---|---|
| Cinco fichas C01 a C05 | Coincidieron los cinco resultados funcionales y los 24 intervalos anotados. En los mensajes UVM también coincidieron severidad e ID. Las fichas seleccionan evidencias y sus conteos parciales se interpretaron en ese alcance. |
| Diez casos funcionales | Coincidieron los diez resultados funcionales y los conteos UVM de los ocho casos que los especifican. La búsqueda recuperó las referencias de evidencia del manifiesto. |
| 43 casos de robustez | Coincidieron los conteos y el resultado dentro de los grupos de texto equivalente. Las capturas parciales y los recortes conocidos quedaron sin PASS. |
| FPU real | Se extrajeron 20 publicaciones y 20 recepciones por cada canal `req` y `rsp`. El resultado funcional fue `INDETERMINADO` por pérdida de decodificación. |
| Controles de la API | Se comprobaron paginación, intervalos de tiempo, unidades explícitas, ID vacío, alcance de múltiples archivos, sumarios repetidos, captura dañada y precedencia de la evidencia de fallo. |

Para reproducir la prueba combinada desde la raíz del proyecto:

```powershell
python -B -m unittest semana_3.test_consultas semana_2.test_ingestion.IngestionTests semana_2.test_watchdog -v
```

## Archivos Vivado

La validación usó los índices locales y descubrió otras salidas de herramientas por extensión. Pasó cada archivo por la entrada de ingestión y consultó la captura por medio de `RunIndex`. Contrastó los conteos y números de línea UVM con un lector independiente de encabezados en los registros físicos. También comprobó fragmentos, el total de búsqueda, la disponibilidad de cursor, el hash inicial y el hash final de cada archivo. La prueba de veredictos del ejecutor se aplica a las entradas que enlazan un `xsim.log`.

| Lote | Archivos verificados | Líneas físicas | Eventos | Errores de validación |
|---|---:|---:|---:|---:|
| `uvm_projects_vivado` | 1 479 | 498 566 | 189 806 | 0 |
| `uvm_projects_vivado_variants` | 2 817 | 2 607 926 | 1 434 397 | 0 |
| **Total** | **4 296** | **3 106 492** | **1 624 203** | **0** |

Los índices aportaron 3 334 archivos y la búsqueda por extensión añadió 962. La ejecución duró 642,81 segundos. Los 324 casos etiquetados `UVM_ERROR` por el ejecutor y con `xsim.log` dieron `FAIL` en la API.

Las diferencias del resumen UVM se documentan en la API como `discrepancy` cuando difieren los totales y como `ambiguous` cuando hay un problema de alcance o estructura. Ambas categorías describen la evidencia del archivo. Los errores de validación se registran en un campo aparte.

| Lote | Resúmenes coincidentes | Con diferencia | Ambiguos |
|---|---:|---:|---:|
| `uvm_projects_vivado` | 157 | 113 | 26 |
| `uvm_projects_vivado_variants` | 153 | 1 200 | 0 |

En una revisión dirigida de 32 simulaciones etiquetadas PASS en los índices, los 21 casos con assertions externas quedaron `INDETERMINADO` y los 11 con `$cast failed` quedaron `FAIL`. El criterio local exige marca explícita de éxito, cierre y evidencia suficiente. La comparación con el ejecutor permite auditar diferencias de criterio.

Consulta el [resultado reproducible en JSON](resultados_vivado.json) y el [contrato de la API](README.md).
