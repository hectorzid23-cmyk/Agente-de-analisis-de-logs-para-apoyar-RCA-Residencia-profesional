# Informe de pruebas de ingestión con datos reales de Vivado

## Actualización del 18 de noviembre de 2026

Se incorporó el acuerdo sobre assertions externas a UVM. Esas evidencias se conservan en `data.functional_evidence.assertions` y producen `INDETERMINADO`, incluso con un marcador de éxito. La advertencia `assertion_requires_review` permite que RCA evalúe el testbench y la infraestructura. Los errores UVM, `TEST FAILED` y otros errores explícitos independientes conservan su precedencia de `FAIL`.

La validación enfocada terminó con 17 pruebas aprobadas. Incluyó los 32 casos reales previamente señalados, con verificación de hashes de las fuentes externas. Con la regla nueva, 21 corresponden a assertions y quedan `INDETERMINADO`. Los once restantes contienen errores de `$cast` y conservan `FAIL`. Cinco de las assertions usan el mensaje `Assertion violation` en variantes `booth_mult2_top__neg_test`.

Las secciones siguientes y `resultados_pruebas_vivado.json` documentan la ejecución exhaustiva del 17 de noviembre bajo la política anterior. Los totales de clasificación de esa ejecución son históricos. La validación del 18 de noviembre comprende las regresiones locales, los 32 casos reales afectados y las pruebas multietapa. El comportamiento vigente está descrito en `contrato_ingestion.md`.

## Ejecución exhaustiva del 17 de noviembre de 2026

Revisión del 17 de noviembre de 2026. La batería terminó con **16 pruebas aprobadas, cero errores y cero omisiones**

Se procesaron **4 296 archivos de salida y 3 106 492 líneas**, correspondientes a 476 696 653 bytes de entrada. Los lotes se leyeron desde la carpeta hermana `Archivos-adicionales-residencia`.

## Cobertura

| Conjunto | Casos de referencia | Archivos procesados | Indexados previamente | Adicionales descubiertos | Líneas verificadas | Bytes de entrada |
|---|---:|---:|---:|---:|---:|---:|
| uvm_projects_vivado | 415 | 1 479 | 1 281 | 198 | 498 566 | 63 937 585 |
| uvm_projects_vivado_variants | 1 293 | 2 817 | 2 053 | 764 | 2 607 926 | 412 759 068 |

Los 1 708 casos de referencia comparten algunos logs de compilación y elaboración. Cada ruta se ingirió una sola vez dentro de cada conjunto. Los logs históricos, las consolas y los diarios de comandos también entraron en la prueba. Los 962 archivos adicionales se encontraron buscando `.log`, `.out`, `.rpt`, `.lst`, `.jou` y `transcript`.

| Estado del ejecutor del asesor | Primer lote | Lote de variantes |
|---|---:|---:|
| PASS | 80 | 908 |
| UVM_ERROR | 26 | 298 |
| COMPILE_ERROR | 239 | 0 |
| ELAB_ERROR | 63 | 0 |
| NO_SUMMARY | 3 | 36 |
| TIMEOUT | 4 | 51 |

El primer lote contiene 112 logs de simulación. Uno de sus cuatro TIMEOUT corresponde a una etapa previa. El segundo contiene 1 293 logs de simulación de 140 pruebas base. Se comprobaron los veredictos individuales contra los resúmenes entregados.

## Comprobaciones realizadas

- Captura mediante la función pública `ingest_log`, tanto por archivo como con compilación, elaboración y simulación en una misma llamada.
- Tamaño y SHA-256 de los archivos indexados frente a sus referencias previas. Para las salidas descubiertas se calculó un hash inicial.
- Igualdad byte a byte de cada instantánea y comprobación posterior del hash de la fuente externa.
- Igualdad entre el manifiesto publicado y la respuesta de la función, con validación JSON Schema de todas las respuestas.
- Reconstrucción de todas las líneas físicas, terminadores, numeración e identificadores. Cada diccionario de registro se comparó completo con el esperado. JSON Schema también validó registros representativos limpios, dañados y finales.
- Referencias a líneas intactas para los nombres de prueba, la verbosidad, el cierre y las evidencias funcionales.
- Reconstrucción literal de todos los bloques multilínea candidatos y comprobación de sus intervalos.
- Offsets y longitudes de todas las secuencias sustituidas durante la recuperación de UTF-8.
- Nombre de prueba y nivel declarado en los logs de las variantes frente a sus metadatos.
- Detección de FAIL en los 324 casos etiquetados UVM_ERROR.
- Regresiones de codificación, autorización de rutas, recortes, conflictos de nombres, publicación incompleta y recuperación de bloqueos de Windows.
- Los 43 casos de robustez, los 10 controles funcionales y las cinco fichas con sus 24 fragmentos siguen pasando sus comprobaciones originales.

Las capturas temporales se eliminaron después de cada caso. El informe JSON guarda las métricas y el resultado por ruta.

## Observaciones

### Codificación e integridad

Los 112 logs de simulación del primer lote y 1 292 de los 1 293 del segundo contienen bytes incompatibles con UTF-8. En varias muestras aparecen en rutas de archivos impresas por Vivado o UVM. Se verificaron 25 671 grupos de bytes sustituidos.

El lector conserva la copia binaria exacta, publica las sustituciones en los registros y marca las líneas afectadas. Esas líneas quedan excluidas de la extracción automática de evidencia. La captura resulta `partial` y mantiene la evidencia intacta disponible.

La búsqueda ampliada encontró `dighrasker__MultiCore_L2_Cache/sim.out`, un ejecutable ELF de 1 359 008 bytes. Su captura conservó el binario y devolvió `decode_error`, con el índice textual descartado conforme al contrato.

También hubo 56 entradas vacías o sin texto significativo, cinco archivos con nombres de prueba discrepantes y tres sin terminador final. Los conflictos incluyen archivos históricos que reúnen varias pruebas. Las advertencias quedan registradas por archivo.

| Estado de captura | Primer lote | Lote de variantes |
|---|---:|---:|
| ok | 1 363 | 1 523 |
| partial | 116 | 1 294 |

`partial` informa sobre la integridad y consistencia de la captura. Los errores de una simulación pueden coexistir con una captura `ok`, y la evidencia de un fallo puede conservarse en una captura `partial`.

### Recortes ya presentes

Se verificaron los 21 logs de AXI-DMA recortados antes de recibirlos, uno en el primer lote y veinte en el segundo. Las pruebas transmiten `known_truncated=True`. El hash corresponde al archivo empaquetado recibido. La cantidad de líneas representa el contenido disponible.

### Verbosidad

| Nivel declarado | Ejecuciones del lote de variantes |
|---|---:|
| UVM_LOW | 257 |
| UVM_MEDIUM | 265 |
| UVM_HIGH | 257 |
| UVM_FULL | 257 |
| UVM_DEBUG | 257 |

Las regresiones locales también cubren UVM_NONE, un nivel numérico y overrides por componente. Con overrides, el lector mantiene desconocida la estimación efectiva de monitor y scoreboard, porque su resolución requiere topología, fase e ID. Los 112 logs de simulación del primer lote carecen de declaración de verbosidad reconocida y conservan el valor desconocido.

### Etiqueta de referencia y evidencia funcional

El ejecutor del asesor usa el resumen UVM y la ausencia de UVM_ERROR o UVM_FATAL para decidir PASS. El lector aplica el criterio acotado del proyecto, que requiere marcador explícito de éxito, cierre y captura completa. Un error explícito reconocido prevalece aunque haya cierre o un resumen UVM sin errores.

Hay **32 ejecuciones etiquetadas PASS que el lector evalúa como FAIL**, dos en el primer lote y treinta en el segundo. Pertenecen a dos familias.

- `amamory-verification__uvm-basics__basic_top` contiene `ERROR: $cast failed` en la línea 66 del log base. La referencia al código apunta a `my_monitor.sv`, línea 25.
- `bvsnithin__SRAM-Func-Verification-UVM` contiene `Error: ASSERT FAIL: invalid htrans value` en la línea 78 del log base.

En el segundo lote hay quince ejecuciones afectadas por cada familia. Los mensajes son evidencia que excede el criterio UVM usado por el ejecutor original.

| Referencia de las simulaciones | FAIL extraído | INDETERMINADO extraído |
|---|---:|---:|
| PASS del primer lote | 2 | 78 |
| PASS del lote de variantes | 30 | 878 |
| UVM_ERROR de ambos lotes | 324 | 0 |
| NO_SUMMARY de ambos lotes | 12 | 27 |
| TIMEOUT de simulación de ambos lotes | 0 | 54 |

La política actual dejó las restantes ejecuciones etiquetadas PASS en INDETERMINADO por la captura incompleta o la falta de un marcador positivo aceptado. Un resumen de severidades en cero y `$finish` por sí solos dejan ese resultado bajo el contrato vigente.

En el agregado de todos los archivos, incluidos históricos, compilaciones y consolas, se obtuvieron 740 resultados FAIL y 3 556 INDETERMINADO. Estos son estados de evidencia por archivo. Una misma prueba puede tener varios archivos y las consolas pueden reunir múltiples pruebas. Un diagnóstico extraído de `xvlog.log` o `xelab.log` corresponde a la etapa de construcción de la simulación.

`failure_evidence` registra referencias de apoyo, incluidos resúmenes con conteos positivos. El conteo normalizado de eventos UVM y la correlación monitor → scoreboard corresponden al parser y al correlacionador de las etapas posteriores.

## Corrección aplicada

La primera pasada exhaustiva detectó diez `PermissionError / WinError 5` al cambiar de nombre el directorio de preparación para publicar una captura. Los archivos afectados pasaban al procesarse aisladamente.

`ingestion.py` incorpora `publish_capture`, que reintenta exclusivamente los códigos de Windows 5, 32 y 33. Hace hasta seis intentos con esperas de 0,05, 0,1, 0,2, 0,4 y 0,8 segundos. La preparación y la publicación mediante cambio de nombre mantienen su comportamiento atómico.

Las pruebas simulan un bloqueo recuperable, un bloqueo persistente y un error de permisos ajeno a esos códigos. Un bloqueo persistente propaga la excepción al agotar los intentos. Se comprueba que un fallo deja el destino sin capturas publicadas incompletas y que otra ingestión posterior puede funcionar. La repetición completa terminó con cero errores.

## Archivos modificados y añadidos

- `test_ingestion.py` amplía la suite con ambos lotes externos, salidas adicionales, validaciones completas de trazabilidad y pruebas de regresión. Resuelve las rutas desde la carpeta del proyecto y admite `RCA_DATOS_EXTERNOS`. Todos sus temporales se crean dentro del proyecto.
- `ingestion.py` añade la recuperación acotada del bloqueo de publicación.
- `contrato_ingestion.md` documenta las pruebas externas y los reintentos, y actualiza las descripciones de schema_version y RNTST a la implementación 1.1.
- `resultados_pruebas_vivado.json` registra los resultados detallados de los 4 296 archivos.
- `informe_pruebas_vivado.md` contiene este análisis.

## Reproducción

Desde la raíz del proyecto se puede ejecutar lo siguiente.

```powershell
$env:RCA_INFORME_INGESTION = 'semana_2/resultados_pruebas_vivado.json'
python -B -m unittest semana_2.test_ingestion -v
```

Si los lotes cambian de ubicación, `RCA_DATOS_EXTERNOS` permite indicar la carpeta que contiene ambos conjuntos. Un conjunto ausente se reporta como omitido. Un índice inválido o una referencia alterada produce un fallo.

Los resultados detallados están en [resultados_pruebas_vivado.json](resultados_pruebas_vivado.json) y el contrato está en [contrato_ingestion.md](contrato_ingestion.md).
