"""import json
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
        print(json.dumps(response, ensure_ascii=False, indent=2))"""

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