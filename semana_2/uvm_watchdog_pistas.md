# UVM_WARNING y UVM_WATCHDOG como pistas · Semana 2
Actualización: 18 de noviembre de 2026.

UVM_WATCHDOG se incorpora como etiqueta local del proyecto, no como quinta severidad estándar de UVM. Puede aparecer como ID [UVM_WATCHDOG] dentro de un mensaje UVM, o como etiqueta independiente al inicio de línea (UVM_WATCHDOG o [UVM_WATCHDOG]). No se infiere de cualquier mención a la palabra watchdog, no se cuentan las filas numéricas del resumen ni se diagnostica una causa raíz.

data.diagnostic_clues guarda las pistas reconocidas UVM_WARNING y UVM_WATCHDOG. Si un mismo mensaje lleva ambas, se conserva en un solo registro con dos etiquetas. Incluye ID de captura, archivo y línea, texto, severidad original, componente, tiempo literal y archivo/línea fuente si están presentes. Los campos ausentes permanecen null; no se infiere unidad temporal.

Cada pista conserva hasta dos líneas anteriores y dos posteriores, con texto acotado para lectura (1000 caracteres por línea; mensaje hasta 2000). La captura física conserva el texto completo. Las referencias posibles a líneas previas significan sólo proximidad; causal=false. No se implementa agrupación causal ni correlación de transacciones. Las líneas con pérdida de decodificación pueden aparecer en contexto, marcadas como tales, pero no originan pistas.

Ejemplo:
UVM_WARNING watchdog.sv(9) @ 100: env.monitor [UVM_WATCHDOG] Sin progreso observado

Produce labels=[UVM_WARNING,UVM_WATCHDOG], original_severity=UVM_WARNING, automatic_fail=false. El RCA podrá inspeccionar el contexto y decidir si el aviso es relevante. No demuestra timeout fatal ni prueba que el DUT sea responsable.

Si el encabezado original es UVM_ERROR o UVM_FATAL, la severidad sigue activa en las reglas existentes y puede producir FAIL. La etiqueta WATCHDOG no lo rebaja. Una etiqueta independiente no hace fallar el test automáticamente; tampoco basta por sí sola para declarar PASS.

Ubicación: patrones_ingestion.py centraliza CLUE_HEADER y WATCHDOG_LABEL; pistas_ingestion.py recoge evidencia; ingestion.py integra diagnostic_clues; esquemas/ingestion.schema.json permite y exige el campo en las nuevas respuestas. Se conserva schema_version 1.1 como ampliación aditiva de la respuesta vigente. Las capturas históricas son anteriores a esta ampliación; no se regeneran.

Pruebas:
python -B -m unittest semana_2.test_watchdog -v

Cinco pruebas específicas cubren doble etiqueta, severidad fatal, etiqueta independiente, exclusión de agregados/menciones y contexto acotado. También se ejecutaron tres pruebas existentes: autorización/publicación, BOM/terminadores y ajustes_semana_2. Los conjuntos completos de datos no se volvieron a ejecutar en esta ampliación.
