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

"""
======================================================================
VALIDACIÓN Y SIETE EJEMPLOS ADICIONALES DE LA SEMANA 3
======================================================================

Nota: Los ejemplos leen los logs y crean las capturas temporales en semana_3. Los ejemplos 6 y 7 usan un xsim.log de cada lote Vivado.

Ejemplo adicional 1 · Esta variante busca los errores MISMATCH que aparecen en @ 40 y recorre todas las páginas. 
Usa time_unit="raw" para comparar el valor literal del encabezado @ 40.
Salida comprobada · La ejecución devolvió 2 coincidencias, resultado FAIL y los mensajes de las líneas 5 y 6.

# INICIO DEL SCRIPT
from tempfile import TemporaryDirectory

from semana_2.ingestion import ingest_log
from semana_3.consultas import RunIndex

log = "pruebas_funcionales_logs/casos/F01_error_scoreboard.log"
filtros = {
    "severity": "UVM_ERROR",
    "message_id": "MISMATCH",
    "time_from": 40,
    "time_to": 40,
    "time_unit": "raw",
}

with TemporaryDirectory(dir="semana_3") as storage:
    captura = ingest_log(log, allowed_root=".", storage=storage)
    if captura["run_id"] is None:
        raise RuntimeError(captura["warnings"])

    indice = RunIndex(captura["run_id"], storage=storage)
    conteo = indice.count_events(filtros)["data"]
    print("Coincidencias:", conteo["total_matches"])
    print("Resultado de la corrida:", conteo["functional_result"]["result"])

    cursor = None
    while True:
        pagina = indice.search_events(filtros, limit=1, cursor=cursor)["data"]
        for evento in pagina["events"]:
            print(f"Línea {evento['log_line_start']}: {evento['message']}")

        cursor = pagina["next_cursor"]
        if cursor is None:
            break
# FIN DEL SCRIPT

Ejemplo adicional 2 · Variante Warning WARMUP
Cambia el log y los filtros. Este log devuelve una coincidencia en la línea 5 y resultado PASS. El límite de 1 funciona con el bucle tal como está.
Salida comprobada. 1 coincidencia, línea 5, PASS.

# INICIO DEL SCRIPT
from tempfile import TemporaryDirectory

from semana_2.ingestion import ingest_log
from semana_3.consultas import RunIndex

log = "pruebas_funcionales_logs/casos/N02_pass_con_warning.log"
filtros = {"severity": "UVM_WARNING", "message_id": "WARMUP"}

with TemporaryDirectory(dir="semana_3") as storage:
    captura = ingest_log(log, allowed_root=".", storage=storage)
    if captura["run_id"] is None:
        raise RuntimeError(captura["warnings"])

    indice = RunIndex(captura["run_id"], storage=storage)
    conteo = indice.count_events(filtros)["data"]
    print("Coincidencias:", conteo["total_matches"])
    print("Resultado de la corrida:", conteo["functional_result"]["result"])

    cursor = None
    while True:
        pagina = indice.search_events(filtros, limit=1, cursor=cursor)["data"]
        for evento in pagina["events"]:
            print(f"Línea {evento['log_line_start']}: {evento['message']}")

        cursor = pagina["next_cursor"]
        if cursor is None:
            break
# FIN DEL SCRIPT


Ejemplo adicional 3 · Publicaciones y recepciones en un log sintético
Reutiliza un RunIndex para ejecutar dos consultas por tipo. Imprime el identificador y los datos de cada transacción observada.
Salida comprobada. 2 publicaciones y 2 recepciones, con TID 17 y 18.

# INICIO DEL SCRIPT
from tempfile import TemporaryDirectory

from semana_2.ingestion import ingest_log
from semana_3.consultas import RunIndex

log = "pruebas_funcionales_logs/casos/N03_pass_transporte_match.log"

with TemporaryDirectory(dir="semana_3") as storage:
    captura = ingest_log(log, allowed_root=".", storage=storage)
    if captura["run_id"] is None:
        raise RuntimeError(captura["warnings"])

    indice = RunIndex(captura["run_id"], storage=storage)
    for tipo in ("monitor_publish", "scoreboard_receive"):
        pagina = indice.search_events({"type": tipo}, limit=10)["data"]
        print(tipo, "- total:", pagina["total_matches"])
        for evento in pagina["events"]:
            transaccion = evento["transaction"]
            campos = transaccion["fields"]
            print(f"Línea {evento['log_line_start']} | "
                  f"TID {transaccion['transaction_id']} | data={campos['data']}")
# FIN DEL SCRIPT


Ejemplo adicional 4 · Registro FPU real con funciones independientes
Importa count_events y search_events directamente. Cuenta las solicitudes del monitor e imprime hasta tres registros. 
Las dos llamadas usan el mismo identificador de corrida y almacenamiento temporal. Cada llamada abre la captura por su cuenta.
Salida comprobada. 20 solicitudes, estado partial, resultado INDETERMINADO. Se muestran las líneas 74, 81 y 84.

# INICIO DEL SCRIPT
from tempfile import TemporaryDirectory

from semana_2.ingestion import ingest_log
from semana_3.consultas import count_events, search_events

log = "pruebas_archivos_reales_logs/fpu_random_test_seed1.log.txt"
filtros = {"message_id": "FPU_MONITOR_REQ"}

with TemporaryDirectory(dir="semana_3") as storage:
    captura = ingest_log(log, allowed_root=".", storage=storage)
    run_id = captura["run_id"]
    if run_id is None:
        raise RuntimeError(captura["warnings"])

    conteo = count_events(run_id, filtros, storage=storage)
    busqueda = search_events(run_id, filtros, limit=3, storage=storage)
    print("Estado de la consulta:", conteo["status"])
    print("Solicitudes del monitor:", conteo["data"]["total_matches"])
    print("Resultado funcional:", conteo["data"]["functional_result"]["result"])
    for evento in busqueda["data"]["events"]:
        print(f"Línea {evento['log_line_start']}: {evento['message']}")
# FIN DEL SCRIPT


Ejemplo adicional 5 · Recorte conocido y conteo completo
Usa el manifiesto de robustez para recuperar la codificación y el indicador de recorte. Omite filters en count_events 
para contar todos los eventos reconocidos. Imprime el estado de la captura y el motivo del resultado funcional.
Salida comprobada. 65 eventos, estado partial, resultado INDETERMINADO con motivo incomplete_capture.

# INICIO DEL SCRIPT
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from semana_2.ingestion import ingest_log
from semana_3.consultas import count_events

lote = Path("pruebas_robustez_logs")
ruta = "casos/sv_scoreboard/truncado_antes_resumen.log"
manifiesto = json.loads((lote / "manifest.json").read_text(encoding="utf-8"))
caso = next(item for item in manifiesto["casos"] if item["archivo"] == ruta)

with TemporaryDirectory(dir="semana_3") as storage:
    captura = ingest_log(
        ruta,
        allowed_root=lote,
        storage=storage,
        metadata={
            "encoding": caso["codificacion_conocida"],
            "known_truncated": caso["prefijo_truncado"],
        },
    )
    if captura["run_id"] is None:
        raise RuntimeError(captura["warnings"])

    respuesta = count_events(captura["run_id"], storage=storage)
    datos = respuesta["data"]
    resultado = datos["functional_result"]
    print("Estado de la captura:", respuesta["status"])
    print("Eventos:", datos["total_matches"])
    print("Resultado y motivo:", resultado["result"], resultado["reason_code"])
    print("Advertencias:", [aviso["code"] for aviso in respuesta["warnings"]])
# FIN DEL SCRIPT


Ejemplo adicional 6 · Conteo y resumen UVM del lote Vivado original
Localiza una simulación concreta en indice_logs.json. Cuenta mensajes UVM_ERROR con la función independiente 
count_events y contrasta el agregado del resumen UVM. La etiqueta del índice sirve como referencia del ejecutor.
Salida comprobada. 7 mensajes UVM_ERROR, 7 UVM_ERROR declarados y resultado FAIL. El contraste global del resumen informa discrepancy.

# INICIO DEL SCRIPT
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from semana_2.ingestion import ingest_log
from semana_3.consultas import count_events

lote = Path("../Archivos-adicionales-residencia/uvm_projects_vivado")
nombre = "AkarshSri34__Adder-Verification-using-UVM"
indice_lote = json.loads((lote / "indice_logs.json").read_text(encoding="utf-8"))
caso = next(item for item in indice_lote["cases"] if item["test"] == nombre)
log = next(item for item in caso["logs"] if item["path"].endswith("/xsim.log"))

with TemporaryDirectory(dir="semana_3") as storage:
    captura = ingest_log(
        log["path"],
        allowed_root=lote,
        storage=storage,
        metadata={"known_truncated": log.get("known_truncated", False)},
    )
    if captura["run_id"] is None:
        raise RuntimeError(captura["warnings"])

    respuesta = count_events(
        captura["run_id"], {"severity": "UVM_ERROR"}, storage=storage
    )
    datos = respuesta["data"]
    print("Caso:", caso["test"])
    print("Etiqueta del ejecutor:", caso["status"])
    print("Mensajes UVM_ERROR:", datos["total_matches"])
    print("Resultado funcional:", datos["functional_result"]["result"])

    for resumen in datos["uvm_summary"]["reports"]:
        print("Contraste del resumen:", resumen["status"])
        print("UVM_ERROR declarados:", resumen["declared"].get("UVM_ERROR"))
# FIN DEL SCRIPT


Ejemplo adicional 7 · Búsqueda por páginas en una variante Vivado
Consulta una variante de depuración del mismo diseño en el segundo lote. Usa search_events como función independiente, 
combina severidad con texto y recupera todas las páginas de dos eventos.
Salida comprobada. 7 coincidencias distribuidas en cuatro páginas, con líneas 88, 92, 96, 100, 104, 108 y 112.

# INICIO DEL SCRIPT
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from semana_2.ingestion import ingest_log
from semana_3.consultas import search_events

lote = Path("../Archivos-adicionales-residencia/uvm_projects_vivado_variants")
nombre = "AkarshSri34__Adder-Verification-using-UVM__test__dbg"
indice_lote = json.loads((lote / "indice_logs.json").read_text(encoding="utf-8"))
caso = next(item for item in indice_lote["cases"] if item["test"] == nombre)
log = next(item for item in caso["logs"] if item["path"].endswith("/xsim.log"))
filtros = {"severity": "UVM_ERROR", "text": "NOT matched"}

with TemporaryDirectory(dir="semana_3") as storage:
    captura = ingest_log(
        log["path"],
        allowed_root=lote,
        storage=storage,
        metadata={"known_truncated": log.get("known_truncated", False)},
    )
    run_id = captura["run_id"]
    if run_id is None:
        raise RuntimeError(captura["warnings"])

    pagina = search_events(run_id, filtros, limit=2, storage=storage)["data"]
    print("Variante:", caso["test"])
    print("Coincidencias:", pagina["total_matches"])
    while True:
        for evento in pagina["events"]:
            print(f"Línea {evento['log_line_start']}: {evento['message']}")

        cursor = pagina["next_cursor"]
        if cursor is None:
            break
        pagina = search_events(
            run_id, filtros, limit=2, cursor=cursor, storage=storage
        )["data"]
# FIN DEL SCRIPT
"""