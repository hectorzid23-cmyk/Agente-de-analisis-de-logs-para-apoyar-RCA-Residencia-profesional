# Agente de análisis de logs de simulación para apoyar RCA

Proyecto de residencia profesional orientado a facilitar el análisis de causa raíz (RCA) en verificación digital. El agente busca recuperar evidencia trazable de logs de simulación y regresión, como mensajes UVM, fallos de assertions y marcadores de prueba, para que una persona u otra herramienta pueda investigar un fallo.

## Estado del proyecto

El prototipo incluye ingestión en Python, un parser de eventos de simulación y consultas factuales. `count_events` cuenta mensajes individuales, contrasta el resumen UVM y devuelve el resultado funcional. `search_events` recupera eventos paginados con referencias a las líneas originales.

## Estructura

- `semana_1/` contiene la guía de etiquetado y los materiales de preparación de casos.
- `semana_2/` contiene el módulo de ingestión, los esquemas JSON, ejemplos y pruebas.
- [`semana_3/`](semana_3/README.md) contiene el parser, el contrato de consulta, la política funcional y las pruebas.
- `pruebas_funcionales_logs/` contiene casos de prueba y sus resultados de referencia.
- `pruebas_robustez_logs/` contiene casos para evaluar la ingestión con entradas variadas.

## Ejecutar la demostración

Desde la raíz del proyecto, con Python 3 disponible, ejecuta uno de los siguientes comandos:

```powershell
python -m semana_2.demo_manual PASS
python -m semana_2.demo_manual FAIL
python -m semana_2.demo_manual INDETERMINADO
```

Cada ejecución muestra la evidencia encontrada en el log y el resultado funcional de referencia del caso. Las etiquetas provienen del manifiesto de pruebas.

## Conjuntos de datos externos

Las colecciones `uvm_projects_vivado` y `uvm_projects_vivado_variants` se conservan en la carpeta local hermana `../Archivos-adicionales-residencia/`. Cada colección incluye su índice de logs, documentación y procedencia. Para utilizarlas en otro equipo se necesita obtener una copia y proporcionar su ubicación al lector de logs. Esta referencia describe la organización local del proyecto.
