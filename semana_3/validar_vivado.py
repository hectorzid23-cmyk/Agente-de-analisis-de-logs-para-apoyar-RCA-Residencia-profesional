"""Ejecuta la validación reproducible de los dos lotes externos en modo lectura."""
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from semana_2.ingestion import ingest_log
from semana_3.consultas import RunIndex

HERE = Path(__file__).resolve().parent
DATASETS = ("uvm_projects_vivado", "uvm_projects_vivado_variants")
LOG_EXTENSIONS = {".log", ".out", ".rpt", ".lst", ".jou"}
SEVERITY_ORACLE = re.compile(r"^\s*(?:#\s*)?UVM_(INFO|WARNING|ERROR|FATAL)(?:\([^()]+\))?"
                             r"\s+(?!\s*:)[^\s:].*")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def discover(folder, index):
    indexed, simulations = {}, defaultdict(list)
    for case in index["cases"]:
        for item in case["logs"]:
            indexed[item["path"]] = item
            if item["path"].endswith("/xsim.log"):
                simulations[item["path"]].append(case["status"])
    for item in index["historical_candidates"] + index.get("auxiliary_result_logs", []):
        indexed[item["path"]] = item
    files = dict(indexed)

    def raise_walk_error(exc):
        raise exc

    for directory, _, names in os.walk(folder, onerror=raise_walk_error):
        for name in names:
            if Path(name).suffix.lower() in LOG_EXTENSIONS or name == "transcript":
                path = (Path(directory) / name).relative_to(folder).as_posix()
                files.setdefault(path, None)
    return files, len(indexed), simulations


def verify_events(index, capture, storage):
    counted = index.count_events()
    data = counted["data"]
    if data is None or counted["status"] != capture["status"]:
        raise ValueError("La consulta no refleja el estado de ingestión.")
    prov, = capture["provenance"]
    rows = []
    if prov["records"]:
        records = Path(storage) / capture["run_id"] / prov["records"]
        with records.open(encoding="utf-8") as text:
            rows = [json.loads(line) for line in text]
    expected = Counter()
    expected_lines = set()
    for row in rows:
        if not row.get("decoding_lossy") and (m := SEVERITY_ORACLE.match(row["texto_original"])):
            expected["UVM_" + m[1]] += 1
            expected_lines.add(row["log_line_start"])
    if any(data["by_severity"][key] != expected[key] for key in data["by_severity"]):
        raise ValueError(f"Conteo UVM divergente. Oráculo {dict(expected)}, API {data['by_severity']}.")
    if data["total_matches"] != len(index.events):
        raise ValueError("El total de la API difiere del índice.")
    if expected_lines != {event["log_line_start"] for event in index.events if event["severity"]}:
        raise ValueError("Los mensajes UVM no coinciden línea a línea con el oráculo.")
    for event in index.events:
        lines = rows[event["log_line_start"] - 1:event["log_line_end"]]
        if not lines or any(line.get("decoding_lossy") for line in lines):
            raise ValueError("Intervalo inválido o con pérdida de decodificación.")
        if event["fragment"] != "\n".join(line["texto_original"] for line in lines)[:500]:
            raise ValueError("El fragmento no corresponde al intervalo capturado.")
    page = index.search_events(limit=1)["data"]
    if page["total_matches"] != data["total_matches"] or bool(page["next_cursor"]) != (len(index.events) > 1):
        raise ValueError("El total de búsqueda o su paginación difieren del conteo.")
    return data


def evaluate(folder):
    start = monotonic()
    index_file = folder / "indice_logs.json"
    original_index = index_file.read_bytes()
    cases = json.loads(original_index)
    files, indexed, simulations = discover(folder, cases)
    aggregates = {key: Counter() for key in (
        "capture_status", "functional_result", "reasons", "summary_comparison", "uvm_severity", "event_types")}
    matrix = defaultdict(Counter)
    examples = defaultdict(list)
    errors = []
    done = lines = event_count = 0
    with TemporaryDirectory(dir=HERE) as scratch:
        for position, (path, item) in enumerate(files.items(), 1):
            try:
                source = folder / path
                raw = source.read_bytes()
                initial_hash = digest(raw)
                if item and (item["sha256"] != initial_hash or item["bytes"] != len(raw)):
                    raise ValueError("El log difiere del índice de referencia.")
                with TemporaryDirectory(dir=scratch) as storage:
                    truncated = bool(item and item.get("known_truncated"))
                    capture = ingest_log(path, allowed_root=folder, storage=storage,
                                         metadata={"known_truncated": truncated})
                    index = RunIndex(capture["run_id"], storage=storage)
                    data = verify_events(index, capture, storage)
                    outcome = data["functional_result"]
                    if truncated and outcome["result"] == "PASS":
                        raise ValueError("Un recorte conocido produjo PASS.")
                    if "UVM_ERROR" in simulations.get(path, ()) and outcome["result"] != "FAIL":
                        raise ValueError("Se perdió un FAIL señalado como UVM_ERROR por el ejecutor.")
                if digest(source.read_bytes()) != initial_hash:
                    raise ValueError("El hash del log cambió durante la prueba.")
                done += 1
                lines += capture["data"]["lines"]
                event_count += data["total_matches"]
                aggregates["capture_status"][capture["status"]] += 1
                aggregates["functional_result"][outcome["result"]] += 1
                aggregates["reasons"][outcome["reason_code"]] += 1
                aggregates["uvm_severity"].update(data["by_severity"])
                aggregates["event_types"].update(data["by_type"])
                aggregates["summary_comparison"].update(data["uvm_summary"]["comparison_counts"])
                for reference in simulations.get(path, ()):
                    matrix[reference][outcome["result"]] += 1
                bucket = examples[outcome["reason_code"]]
                if len(bucket) < 3:
                    bucket.append(dict(path=path, reference_labels=simulations.get(path, []),
                                       capture_status=capture["status"], sha256=initial_hash,
                                       references=[dict(file_id=e["file_id"], start=e["log_line_start"],
                                                        end=e["log_line_end"]) for e in outcome["evidence"]]))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                errors.append(dict(path=path, error=str(exc)))
            if position % 250 == 0:
                print(f"{folder.name}: {position}/{len(files)} revisados, {len(errors)} errores.", flush=True)
    if index_file.read_bytes() != original_index:
        raise ValueError(f"El índice cambió durante la validación: {folder.name}")
    return dict(files=len(files), indexed=indexed, discovered=len(files) - indexed, verified=done,
                lines=lines, events=event_count, comparison_with_runner=matrix, examples=examples,
                errors=errors, elapsed_seconds=round(monotonic() - start, 2), **aggregates)


def main():
    root = Path(os.environ.get("RCA_DATOS_EXTERNOS", HERE.parent.parent / "Archivos-adicionales-residencia"))
    root = root.resolve()
    if os.name == "nt" and not str(root).startswith("\\\\?\\"):
        root = Path("\\\\?\\" + str(root))
    report = {}
    destination = HERE / "resultados_vivado.json"
    for name in DATASETS:
        report[name] = evaluate(root / name)
        destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{name}: {report[name]['verified']} verificados, {len(report[name]['errors'])} errores.", flush=True)
    return int(any(part["errors"] for part in report.values()))


if __name__ == "__main__":
    raise SystemExit(main())
