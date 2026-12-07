"""Razones y evidencia acotada para la consulta de resumen."""
from semana_3.consultas import DETAIL_LIMIT, bounded_event
from semana_3.parser import time_key

FULL_RUN = "full_run_unfiltered"
REASONS = {
    "explicit_uvm_or_scoreboard_failure": "Hay un UVM_ERROR, UVM_FATAL o discrepancia explícita del scoreboard.",
    "positive_uvm_summary": "El resumen UVM declara un total positivo de errores o fatales.",
    "simulation_not_started": "Falta una ejecución de simulación que produzca evidencia funcional.",
    "explicit_tool_error": "El log contiene un error explícito de la herramienta.",
    "positive_tool_error_count": "La herramienta declara un total positivo de errores.",
    "conflicting_test_markers": "Se necesita confirmar el resultado porque aparecen marcadores de éxito y de fallo.",
    "explicit_test_failure": "El log contiene un marcador explícito de prueba fallida.",
    "assertion_requires_review": "Se necesita revisar la assertion fallida para determinar el resultado funcional.",
    "incomplete_capture": "Se necesita una captura íntegra y unívoca para confirmar el resultado.",
    "missing_success_marker": "Falta un marcador explícito de éxito.",
    "multiple_files_scope_unconfirmed": "Falta confirmar que el éxito y el cierre corresponden al mismo test en la captura de varios archivos.",
    "multiple_test_starts": "Se necesita una captura que identifique el resultado de cada inicio de test.",
    "missing_finish_after_success": "Falta un cierre de simulación posterior al marcador de éxito.",
    "unscoped_uvm_error_total": "Falta identificar el resumen al que pertenecen los totales positivos de UVM.",
    "ambiguous_uvm_summary": "Se necesita un resumen UVM completo y con alcance inequívoco.",
    "seed_conflict": "Se necesita confirmar la semilla de la ejecución porque aparecen valores distintos.",
    "success_then_finish": "El marcador explícito de éxito precede al cierre de la simulación.",
}
CAPTURE_REASONS = {
    "decode_error": "al menos un archivo no pudo decodificarse",
    "decode_replacement": "hay bytes que no pudieron recuperarse",
    "known_truncated": "se conoce un recorte del log",
    "test_name_conflict": "los nombres de test observados discrepan",
    "empty_content": "un archivo carece de contenido significativo",
}
ERROR_TYPES = {"assertion", "scoreboard_mismatch", "test_fail", "tool_error", "transport_mismatch_report"}
METADATA_TEXT_LIMIT = 500
FIELD_LIMIT = 20


def reference(event):
    return {key: event[key] for key in ("event_id", "file_id", "log_file", "log_line_start", "log_line_end")}


def describe_result(result, warnings):
    code = result["reason_code"]
    reason = REASONS[code]
    if code == "incomplete_capture":
        details = [CAPTURE_REASONS[item["code"]] for item in warnings if item["code"] in CAPTURE_REASONS]
        if details:
            reason += " Evidencia disponible: " + ", ".join(details) + "."
    return dict(result, scope=FULL_RUN, reason=reason)


def _bound_fields(fields):
    bounded = {}
    changed = False
    for key, value in fields.items():
        if len(bounded) == FIELD_LIMIT:
            changed = True
            break
        if len(key) > METADATA_TEXT_LIMIT:
            changed = True
            continue
        bounded[key] = value[:METADATA_TEXT_LIMIT] if isinstance(value, str) else value
        changed |= bounded[key] != value
    return bounded, changed


def bounded_detail(event):
    result = bounded_event(event)
    truncated = []
    for key in ("test_name", "component", "message_id", "source_file"):
        if isinstance(result.get(key), str) and len(result[key]) > METADATA_TEXT_LIMIT:
            result[key] = result[key][:METADATA_TEXT_LIMIT]
            truncated.append(key)
    for key in ("observed_fields", "scoreboard_counts"):
        if key in result:
            result[key], changed = _bound_fields(result[key])
            if changed:
                truncated.append(key)
    if "transaction" in result:
        transaction = result["transaction"]
        fields, changed = _bound_fields(transaction.pop("fields"))
        transaction, changed_metadata = _bound_fields(transaction)
        result["transaction"] = dict(transaction, fields=fields)
        if changed or changed_metadata:
            truncated.append("transaction")
    if truncated:
        result["truncated_fields"] = truncated
    return result


def event_samples(events):
    return dict(total=len(events), items=[bounded_detail(event) for event in events[:DETAIL_LIMIT]])


def time_windows(events):
    windows = {}
    for event in events:
        stamp = event["time"]
        if stamp is None:
            continue
        basis = "raw" if stamp["unit"] is None else "with_unit"
        key = event["file_id"], basis
        time = time_key(stamp["value"], stamp["unit"])
        earliest, latest = windows.setdefault(key, [(time, event), (time, event)])
        if time < earliest[0]:
            windows[key][0] = time, event
        if time >= latest[0]:
            windows[key][1] = time, event

    items = []
    for (file_id, basis), ((_, first), (_, last)) in windows.items():
        if len(items) == DETAIL_LIMIT:
            break
        items.append(dict(file_id=file_id, basis=basis,
                          first=dict(reference(first), time=dict(first["time"])),
                          last=dict(reference(last), time=dict(last["time"]))))
    return dict(total=len(windows), items=items)


def correlation_visibility(events):
    sides = {"monitor_publish": [], "scoreboard_receive": []}
    for event in events:
        for role, evidence in sides.items():
            if role in event["types"]:
                evidence.append(event)
    publish, receive = sides.values()
    if publish and receive:
        status, code = "NOT_EVALUATED", "both_sides_observed"
        reason = "Hay publicaciones y recepciones registradas. El emparejamiento requiere la correlación de transacciones."
    elif publish:
        status, code = "NOT_OBSERVABLE", "missing_scoreboard_receive"
        reason = "Faltan registros de recepción del scoreboard."
    elif receive:
        status, code = "NOT_OBSERVABLE", "missing_monitor_publish"
        reason = "Faltan registros de publicación del monitor."
    else:
        status, code = "NOT_OBSERVABLE", "missing_both_sides"
        reason = "Faltan registros de publicación del monitor y de recepción del scoreboard."
    return dict(scope=FULL_RUN, status=status, reason_code=code, reason=reason,
                **{role: dict(total=len(evidence), evidence=[reference(event) for event in evidence[:DETAIL_LIMIT]])
                   for role, evidence in sides.items()})


def summarize_events(events):
    warnings = [event for event in events if event["severity"] == "UVM_WARNING"]
    errors = [event for event in events
              if event["severity"] in {"UVM_ERROR", "UVM_FATAL"} or ERROR_TYPES.intersection(event["types"])]
    emitters = {event["component"] for event in errors if event["component"] is not None}
    warnings.sort(key=lambda event: event["component"] not in emitters)
    return dict(warning_clues=event_samples(warnings), relevant_errors=event_samples(errors),
                time_windows=time_windows(events))
