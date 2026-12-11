"""Sugerencias de observación basadas en la pregunta y en evidencia de la captura."""
import re
import unicodedata

from semana_4.resumen import METADATA_TEXT_LIMIT
from semana_5.agrupacion import _transport_groups
from semana_6.comparacion import evidence, transport_summary

SUGGESTION_LIMIT = 6
EVIDENCE_LIMIT = 5


def _target_record(index, event, records):
    """Vincula también el checker cuando semana 5 respalda un único par."""
    target = event["event_id"]
    if "transport_mismatch_report" in event["types"]:
        groups = _transport_groups(records, index.events, index._event_order, index._epochs)
        for group in groups:
            if any(member["event_id"] == target for member in group.members):
                target = group.propagation["from_event_id"]
                break
    for record in records:
        if any(member["event_id"] == target for member in (*record.monitor, *record.scoreboard)):
            return record
    return None


def _topics(question):
    plain = unicodedata.normalize("NFKD", question.casefold()).encode("ascii", "ignore").decode()
    patterns = {
        "signal": r"\b(?:senal\w*|signal\w*|onda\w*|jerarqui\w*|ruta\w*)\b",
        "assertion": r"\b(?:assert\w*|asercion\w*|sva)\b",
        "warning": r"\b(?:warning\w*|uvm_warning|advertencia\w*|aviso\w*)\b",
        "transport": r"\b(?:monitor\w*|scoreboard\w*|correl\w*|transporte\w*|transacci\w*|recep\w*|public\w*|perdid\w*|recib\w*)\b",
        "identity": r"\b(?:id|ids|tid|transaction_id|identidad\w*|identific\w*|duplic\w*|ambigu\w*|emparej\w*)\b",
        "payload": r"\b(?:dato\w*|data|payload|operando\w*|valor\w*|campo\w*|alter\w*|diferenc\w*)\b",
        "closure": r"\b(?:cierre\w*|cerr\w*|coverage|cobertura|finish|final\w*|trunc\w*|indeterminado|pass|fail)\b",
    }
    return {name for name, pattern in patterns.items() if re.search(pattern, plain)}


def _signal_for_question(occurrences, question):
    first = None
    for occurrence in occurrences:
        path = occurrence["signal_path"]
        if first is None:
            first = path
        if re.search(rf"(?<![\w./$]){re.escape(path)}(?![\w/$\[]|\.\w)", question):
            return path, True
    return first, False


def suggest(index, event, question, context, signals):
    topics = _topics(question)
    path, explicitly_requested = _signal_for_question(signals, question)
    if explicitly_requested:
        topics.add("signal")
    epoch = index._epochs[event["event_id"]]
    neighbors = [item for item in context["neighboring_events"] if index._epochs[item["event_id"]] == epoch]
    global_transport, records = index._transport
    local = [record for record in records
             if record.key["file_id"] == event["file_id"] and record.key["epoch"] == epoch]
    target = _target_record(index, event, local)
    relevant = [target] if target else local
    monitor = [item for record in relevant for item in record.monitor]
    scoreboard = [item for record in relevant for item in record.scoreboard]
    suggestions = []

    def add(code, missing, point, recommendation, justification, supporting=()):
        references = {event["event_id"]: evidence(index.run_id, event)}
        for item in supporting:
            if len(references) >= EVIDENCE_LIMIT:
                break
            references.setdefault(item["event_id"], evidence(index.run_id, item))
        suggestions.append(dict(code=code, missing_evidence=missing, instrumentation_point=point,
                                recommendation=recommendation, justification=justification,
                                evidence=list(references.values())))

    if "signal" in topics:
        if path:
            add("signal_path", "Falta una serie de muestras sincronizadas de la señal indicada.",
                f"Punto de observación de {path}.",
                f"Registrar signal_path={path}, su valor, el instante con unidad y el ciclo antes y después del evento.",
                "El evento imprime esta ruta y permite identificar qué señal muestrear.")
        else:
            add("signal_path", "El evento carece de una ruta jerárquica de señal explícita.",
                "Punto del testbench donde se obtiene el valor observado.",
                "Registrar signal_path con la ruta verificada en el diseño, valor, ciclo e instante con unidad.",
                "El dato registrado necesita una referencia directa a la señal para poder localizarlo.")

    if "assertion" in topics or "assertion" in event["types"]:
        source = event.get("source_file")
        point = "Evaluación de la propiedad."
        if source and len(source) <= METADATA_TEXT_LIMIT:
            point = f"Evaluación de la propiedad en {source}:{event['source_line']}."
        add("assertion_context", "Falta el estado de la propiedad en los ciclos que llevaron al reporte.",
            point, "Registrar nombre, ámbito, reloj, reset, condición de deshabilitación, antecedente y consecuente.",
            "La secuencia de muestras permite revisar el instante de evaluación y sus condiciones de activación.",
            [item for item in neighbors if "assertion" in item["types"]])

    if "warning" in topics or event["severity"] == "UVM_WARNING" or "tool_warning" in event["types"]:
        add("warning_context", "Falta identificar la condición que activó el aviso y cuándo se despejó.",
            "Emisor del aviso y punto de muestreo inmediatamente anterior.",
            "Registrar ID, componente, condición de disparo, valores observados, tiempo con unidad y recuperación.",
            "El contexto permite revisar si el aviso fue transitorio y qué otros eventos compartieron su condición.",
            [item for item in neighbors if item["severity"] == "UVM_WARNING"
             or (event["component"] and item["component"] == event["component"])])

    transport_question = bool(topics.intersection({"transport", "identity", "payload"}))
    if target or transport_question or (not topics and not suggestions):
        if not monitor:
            add("monitor_publish", "Falta observar la publicación del monitor para el tramo consultado.",
                "Monitor, justo antes de publicar la transacción por su puerto de análisis.",
                "Emitir MON_PUBLISH con transaction_id, canal, interfaz, sentido, ocurrencia, segmento, datos y tiempo.",
                "La publicación permite comprobar qué transacción salió del monitor.", scoreboard)
        if not scoreboard:
            add("scoreboard_receive", "Falta observar la recepción en el scoreboard para el tramo consultado.",
                "Entrada del scoreboard, al recibir la transacción y antes de transformarla.",
                "Emitir SCB_RECEIVE con la identidad, los datos y el tiempo de recepción de la transacción.",
                "El registro de entrada permite contrastar lo recibido con la publicación del monitor.", monitor)
        uncertain = [record for record in relevant if record.reason_code in {
            "missing_identity", "overlapping_identity", "reused_identity", "receive_before_publish",
            "duplicate_explicit_occurrence"}]
        if uncertain or "identity" in topics:
            samples = uncertain[0] if uncertain else target
            add("transaction_identity", "Se necesita distinguir cada ocurrencia y verificar el orden de ambos extremos.",
                "Publicación del monitor y entrada del scoreboard.",
                "Registrar el mismo TID, canal, interfaz, sentido, ocurrencia, segmento de reset o flush y beat aplicable.",
                "La clave y la secuencia distinguen reutilizaciones de ID, reintentos y duplicados.",
                samples.monitor + samples.scoreboard if samples else monitor[:1] + scoreboard[:1])
        affected = [record for record in relevant if record.status == "field_mismatch"
                    or record.reason_code == "insufficient_fields"]
        if affected or "payload" in topics:
            samples = affected[0] if affected else target
            fields = [item[0] for item in samples.differences] if samples else []
            detail = f" Revisar los campos {', '.join(fields)}." if fields else ""
            add("transaction_payload", "Falta localizar en qué punto se conservaron o cambiaron los datos.",
                "Salida del monitor y entrada del scoreboard, antes de cualquier transformación.",
                "Registrar con la misma identidad los datos, la dirección y los controles comparables." + detail,
                "Los valores en ambos extremos permiten revisar la integridad del transporte campo por campo.",
                samples.monitor + samples.scoreboard if samples else monitor[:1] + scoreboard[:1])

    if not global_transport["closure"]["confirmed"] and (target or transport_question or "closure" in topics):
        add("transport_closure", "Falta demostrar la cobertura completa del registro de transporte.",
            "Final del tramo monitor a scoreboard, tras procesar los mensajes pendientes.",
            "Registrar TRANSPORT_CLOSED por canal y segmento cuando se hayan emitido todas las publicaciones y recepciones.",
            "Para confirmar una ausencia se necesitan los dos lados, una captura íntegra y cierre posterior.",
            monitor[-1:] + scoreboard[-1:])

    result_code = index.functional_result["reason_code"]
    if "closure" in topics or result_code in {"missing_finish_after_success", "missing_success_marker", "incomplete_capture"}:
        add("simulation_closure", "Se necesita comprobar que el resultado y el cierre corresponden a la misma ejecución.",
            "Fin del test y terminación de la simulación.",
            "Registrar el nombre del test, el resultado explícito, su tiempo y el cierre posterior. Conservar el log completo.",
            "El marcador de resultado y el cierre permiten verificar el alcance de la evidencia funcional.",
            [item for item in neighbors if set(item["types"]).intersection({"test_pass", "test_fail", "finish"})])

    if not suggestions:
        add("event_context", "Se necesita observar el estado inmediatamente anterior y posterior al reporte.",
            "Punto de emisión del evento seleccionado.",
            "Registrar el ID del mensaje, el componente, el estado observado y el instante con unidad en ambos puntos.",
            "La secuencia permite contrastar el reporte con su contexto y distinguir eventos repetidos.", neighbors)
    return dict(event=evidence(index.run_id, event), question=question,
                suggestions=suggestions[:SUGGESTION_LIMIT], correlation=transport_summary(index))
