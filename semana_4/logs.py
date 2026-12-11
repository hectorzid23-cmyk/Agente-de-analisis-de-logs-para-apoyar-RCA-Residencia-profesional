"""Comandos humanos para la captura y consulta de registros de simulación."""
import argparse
import json
import sys

from semana_2.ingestion import SCHEMA_VERSION as INGEST_VERSION
from semana_2.ingestion import ingest_log
from semana_3.consultas import FILTERS
from semana_4.consultas import RunIndex
from semana_4.resumen import describe_result


def _add_filters(parser):
    for name in sorted(FILTERS):
        parser.add_argument("--" + name.replace("_", "-"))


def _parser():
    parser = argparse.ArgumentParser(prog="logs", description="Consulta registros de simulación capturados.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--storage", required=True, help="Directorio local de capturas.")
    common.add_argument("--json", action="store_true", help="Emite la respuesta de la API en JSON.")
    commands = parser.add_subparsers(dest="command", required=True)

    ingest = commands.add_parser("ingest", parents=[common], help="Captura uno o más logs.")
    ingest.add_argument("paths", nargs="+", metavar="RUTA")
    ingest.add_argument("--allowed-root", default=".", help="Raíz autorizada (directorio actual por defecto).")
    ingest.add_argument("--encoding", help="Codificación explícita admitida por la ingestión.")
    ingest.add_argument("--known-truncated", action="store_true", help="Marca el log como recortado.")

    queries = {
        "summary": "Resume la evidencia de una corrida.",
        "count": "Cuenta eventos con filtros opcionales.",
        "search": "Busca eventos paginados.",
        "context": "Muestra las líneas cercanas a un evento.",
        "signals": "Busca referencias de señal por evento o ruta.",
        "correlate": "Contrasta publicaciones del monitor con recepciones del scoreboard.",
        "group": "Agrupa eventos con evidencia compartida.",
        "compare": "Compara los eventos de dos corridas.",
        "suggest": "Sugiere qué registrar para investigar un evento.",
    }
    for name, description in queries.items():
        command = commands.add_parser(name, parents=[common], help=description)
        if name == "compare":
            command.add_argument("base_run_id")
            command.add_argument("new_run_id")
        else:
            command.add_argument("run_id")
        if name in {"summary", "count", "search", "correlate", "group", "compare"}:
            _add_filters(command)
        if name in {"search", "signals", "correlate", "group", "compare"}:
            command.add_argument("--limit", type=int, default=20)
            command.add_argument("--cursor")
        if name == "suggest":
            command.add_argument("event_id")
            command.add_argument("--question", required=True, help="Pregunta sobre el evento.")
        if name == "context":
            command.add_argument("event_id")
            command.add_argument("--before", type=int, default=5)
            command.add_argument("--after", type=int, default=5)
        if name == "signals":
            selector = command.add_mutually_exclusive_group(required=True)
            selector.add_argument("--event-id")
            selector.add_argument("--signal-path")
    return parser


def _execute(args):
    if args.command == "ingest":
        metadata = {"known_truncated": args.known_truncated}
        if args.encoding is not None:
            metadata["encoding"] = args.encoding
        try:
            return ingest_log(args.paths, allowed_root=args.allowed_root, storage=args.storage, metadata=metadata)
        except OSError as exc:
            return dict(schema_version=INGEST_VERSION, run_id=None, test_name=None, status="partial",
                        query={"operation": "ingest_log"}, data=None, provenance=[],
                        warnings=[dict(code="io_error", message=f"No se pudo guardar la captura. {exc}")])

    filters = {key: value for key, value in vars(args).items() if key in FILTERS and value is not None}
    if args.command in {"correlate", "group"}:
        from semana_5.consultas import correlate_monitor_scoreboard, group_related_events

        query = correlate_monitor_scoreboard if args.command == "correlate" else group_related_events
        return query(args.run_id, filters, storage=args.storage, limit=args.limit, cursor=args.cursor)

    if args.command in {"compare", "suggest"}:
        from semana_6.consultas import compare_runs, suggest_instrumentation

        if args.command == "compare":
            return compare_runs(args.base_run_id, args.new_run_id, filters, storage=args.storage,
                                limit=args.limit, cursor=args.cursor)
        return suggest_instrumentation(args.run_id, args.event_id, args.question, storage=args.storage)

    index = RunIndex(args.run_id, storage=args.storage)
    if args.command == "summary":
        return index.get_log_summary(filters)
    if args.command == "count":
        return index.count_events(filters)
    if args.command == "search":
        return index.search_events(filters, limit=args.limit, cursor=args.cursor)
    if args.command == "context":
        return index.get_event_context(args.event_id, before=args.before, after=args.after)
    return index.get_signal_refs(args.event_id, args.signal_path, limit=args.limit, cursor=args.cursor)


def _location(ref):
    line = ref.get("log_line_start", ref.get("line"))
    end = ref.get("log_line_end", line)
    interval = f"{line}-{end}" if end != line else str(line)
    place = ref.get("log_file", ref.get("file_id", "archivo desconocido"))
    identity = ref.get("event_id") or ref.get("line_event_id")
    return f"{place}:{interval}" + (f" · {identity}" if identity else "")


def _show_events(events):
    for event in events:
        details = event["severity"] or ", ".join(event["types"])
        print(_visible(f"  {_location(event)} · {details} · {event['message']}"))


def _show_signals(signals):
    for occurrence in signals:
        details = [occurrence["signal_path"], _location(occurrence)]
        if occurrence["time"] is not None:
            details.append(occurrence["time"]["literal"])
        if "source_file" in occurrence:
            details.append(f"Fuente {occurrence['source_file']}:{occurrence['source_line']}")
        print(_visible("  " + " · ".join(details)))


def _visible(text):
    return "".join(char if char.isprintable() else char.encode("unicode_escape").decode("ascii") for char in text)


def _show_counts(counts):
    print(f"Eventos seleccionados {counts['total_matches']}")
    uvm = ", ".join(f"{key} {value}" for key, value in counts["by_severity"].items())
    print(f"  {uvm}, sin severidad UVM {counts['without_uvm_severity']}")
    if counts["by_type"]:
        print("  Por tipo " + ", ".join(f"{name} {total}" for name, total in counts["by_type"].items()))


def _show_result(result):
    print(f"Resultado funcional {result['result']} ({result['reason_code']}). {result['reason']}")
    for ref in result["evidence"]:
        print(_visible(f"  {_location(ref)}"))


def _show_summary(data):
    _show_result(data["functional_result"])
    _show_counts(data["counts"])
    correlation = data["correlation"]
    print(f"Correlación {correlation['status']} ({correlation['reason_code']}). {correlation['reason']}")
    for role in ("monitor_publish", "scoreboard_receive"):
        print(f"  {role} {correlation[role]['total']}")
        for ref in correlation[role]["evidence"]:
            print(_visible(f"    {_location(ref)}"))
    for key, title in (("warning_clues", "Pistas UVM_WARNING"), ("relevant_errors", "Errores relevantes")):
        print(f"{title} {data[key]['total']}")
        _show_events(data[key]["items"])
    if data["time_windows"]["total"]:
        print(f"Ventanas temporales {data['time_windows']['total']}")
        for window in data["time_windows"]["items"]:
            first, last = window["first"], window["last"]
            print(_visible(f"  {window['basis']} · {first['time']['literal']} ({_location(first)})"
                           f" a {last['time']['literal']} ({_location(last)})"))


def _show_context(data):
    print("Evento")
    _show_events([data["event"]])
    print("Líneas físicas")
    for line in data["lines"]:
        marks = " [decodificación con pérdida]" if line["decoding_lossy"] else ""
        if line["text_truncated"]:
            marks += " [texto recortado]"
        print(_visible(f"  {line['log_line_start']} {line['texto_original']}{marks}"))
    if data["neighboring_events_total"]:
        print(f"Eventos vecinos {data['neighboring_events_total']}")
        _show_events(data["neighboring_events"])
    for source in data["references"]["source_locations"]:
        print(_visible(f"Fuente {source['source_file']}:{source['source_line']} · {_location(source)}"))
    if data["references"]["signal_refs_total"]:
        print(f"Referencias de señal {data['references']['signal_refs_total']}")
        _show_signals(data["references"]["signal_refs"])


def _show_correlation(data):
    print(f"Correlación {data['status']} ({data['reason_code']}). {data['reason']}")
    print("Registros de la corrida " + ", ".join(f"{key} {value}" for key, value in data["counts"].items()))
    for ref in data["closure"]["evidence"]:
        print(_visible(f"  Cierre de transporte · {_location(ref)}"))
    print(f"Registros seleccionados {data['total_matches']}")
    for record in data["records"]:
        print(_visible(f"  {record['status']} · {record['reason']}"))
        for side, label in (("monitor", "Monitor"), ("scoreboard", "Scoreboard")):
            for ref in record[side]:
                print(_visible(f"    {label} · {_location(ref)}"))
        for difference in record["differences"]:
            print(_visible(f"    {difference['field']} · monitor {difference['monitor']}"
                           f" · scoreboard {difference['scoreboard']}"))


def _show_groups(data):
    print(f"Grupos candidatos {data['total_matches']}")
    for group in data["groups"]:
        confidence = group["confidence"]
        print(_visible(f"  {group['relation_type']} · {group['rule']}"))
        print(_visible(f"    Confianza {confidence['level']} · {confidence['reason']}"))
        evidence = group["evidence"]
        if group["relation_type"] == "signal":
            print(_visible(f"    Ruta {evidence['signal_path']}"))
        elif group["relation_type"] == "assertion":
            print(_visible(f"    Assertion {evidence['assertion_name']}"
                           f" · {evidence['source_file']}:{evidence['source_line']}"))
        elif group["relation_type"] == "message_component_time":
            print(_visible(f"    ID {evidence['message_id']} · Componente {evidence['component']}"))
        for member in group["members"]:
            print(_visible(f"    {_location(member)}"))
        if propagation := group["propagation"]:
            print(_visible(f"    Orden observado {propagation['from_event_id']} → {propagation['to_event_id']}"))
    print(f"Eventos sin relación demostrable {data['unrelated']['total']}")
    for ref in data["unrelated"]["items"]:
        print(_visible(f"  {_location(ref)}"))


def _show_comparison(data):
    for key, label in (("base", "Base"), ("new", "Nueva")):
        run = data[key]
        print(_visible(f"{label} {run['run_id']} · test {run['test_name']} · semilla {run['seed']}"))
        _show_result(run["functional_result"])
        correlation = run["correlation"]
        print(_visible(f"Correlación {correlation['status']} · {correlation['reason']}"))
        _show_counts(run["counts"])
    deltas = data["count_deltas"]
    print(f"Cambio de eventos (nueva menos base) {deltas['total_matches']:+d}")
    for field, title in (("by_severity", "Por severidad"), ("by_type", "Por tipo")):
        print(title + " " + ", ".join(f"{k} {v:+d}" for k, v in deltas[field].items()))
    print("Clasificación " + ", ".join(f"{k} {v}" for k, v in data["counts"].items()))
    for record in data["records"]:
        print(_visible(f"  {record['status']} · {record['reason']}"))
        for side, label in (("before", "Base"), ("after", "Nueva")):
            if record[side]:
                print(f"  {label} ({record[side + '_total']})")
                _show_events(record[side])
        for change in record["differences"]:
            print(_visible(f"    {change['field']} · {change['before']} → {change['after']}"))


def _show_suggestions(data):
    _show_events([data["event"]])
    print(_visible(f"Pregunta · {data['question']}"))
    print(_visible(f"Correlación {data['correlation']['status']} · {data['correlation']['reason']}"))
    for item in data["suggestions"]:
        print(_visible(f"[{item['code']}] {item['instrumentation_point']}"))
        print(_visible(f"  Evidencia faltante · {item['missing_evidence']}"))
        print(_visible(f"  Acción · {item['recommendation']}"))
        print(_visible(f"  Justificación · {item['justification']}"))
        for ref in item["evidence"]:
            print(_visible(f"  {_location(ref)}"))


def _human(response, command):
    print(f"Estado {response['status']}")
    if command != "compare" and response["run_id"]:
        print(f"Corrida {response['run_id']}")
    if command != "compare" and response["test_name"] is not None:
        print(_visible(f"Test {response['test_name']}"))
    for item in response["warnings"]:
        print(_visible(f"Advertencia [{item['code']}] {item['message']}"))
    data = response["data"]
    if data is None:
        return
    if command == "ingest":
        print(f"Archivos capturados {data['files_processed']}. Líneas {data['lines']}.")
        for file in response["provenance"]:
            print(_visible(f"  {file['file_id']} · {file['log_file']} · {file['line_count']} líneas"))
    elif command == "summary":
        _show_summary(data)
    elif command == "count":
        _show_result(describe_result(data["functional_result"], response["warnings"]))
        _show_counts(data)
    elif command == "search":
        print(f"Eventos coincidentes {data['total_matches']}")
        _show_events(data["events"])
    elif command == "context":
        _show_context(data)
    elif command == "signals":
        print(f"Referencias de señal {data['total_matches']} ({data['status']})")
        _show_signals(data["occurrences"])
    elif command == "correlate":
        _show_correlation(data)
    elif command == "group":
        _show_groups(data)
    elif command == "compare":
        _show_comparison(data)
    elif command == "suggest":
        _show_suggestions(data)
    if data.get("next_cursor"):
        print(f"Cursor siguiente {data['next_cursor']}")


def main(argv=None):
    args = _parser().parse_args(argv)
    response = _execute(args)
    if args.json:
        print(json.dumps(response, ensure_ascii=False))
    else:
        _human(response, args.command)
    if response["status"] == "invalid_input":
        return 2
    return 0 if response["data"] is not None else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
