"""Pistas de diagnóstico; no atribuye causa raíz ni cambia el resultado funcional."""
from collections import deque
import json
from semana_2.patrones_ingestion import CLUE_HEADER, WATCHDOG_LABEL


def collect_clues(records):
    clues, active = [], []
    before = deque(maxlen=2)
    with records.open(encoding="utf-8") as src:
        for raw in src:
            row = json.loads(raw)
            ref = dict(file_id=row["file_id"], event_id=row["event_id"],
                       line=row["log_line_start"], text=row["texto_original"][:1000],
                       decoding_lossy=bool(row.get("decoding_lossy")))
            for clue, remaining in active:
                clue["context_after"].append(ref)
            active = [(clue, n-1) for clue, n in active if n > 1]
            body = row["texto_original"]
            header = CLUE_HEADER.match(body)
            if not row.get("decoding_lossy") and header:
                severity = header["severity"]
                message_id = header["id"]
                labels = []
                if severity == "UVM_WARNING":
                    labels.append("UVM_WARNING")
                if severity == "UVM_WATCHDOG" or message_id == "UVM_WATCHDOG":
                    labels.append("UVM_WATCHDOG")
                if labels:
                    clue = dict(file_id=row["file_id"], event_id=row["event_id"],
                                log_line_start=row["log_line_start"], log_line_end=row["log_line_end"],
                                labels=labels, original_severity=None if severity == "UVM_WATCHDOG" else severity,
                                original_label=severity, message_id=message_id,
                                component=header["component"], time_literal=header["time"],
                                source_file=header["source"], source_line=int(header["source_line"]) if header["source_line"] else None,
                                text=body[:2000], context_before=list(before), context_after=[],
                                possible_relations=[dict(event_id=x["event_id"], rule="precede_en_dos_lineas",
                                                         causal=False) for x in before if not x["decoding_lossy"]],
                                root_cause_confirmed=False, automatic_fail=False)
                    clues.append(clue)
                    active.append((clue, 2))
            elif not row.get("decoding_lossy") and WATCHDOG_LABEL.match(body):
                clue = dict(file_id=row["file_id"], event_id=row["event_id"],
                            log_line_start=row["log_line_start"], log_line_end=row["log_line_end"],
                            labels=["UVM_WATCHDOG"], original_severity=None, original_label="UVM_WATCHDOG",
                            message_id=None, component=None, time_literal=None, source_file=None, source_line=None,
                            text=body[:2000], context_before=list(before), context_after=[],
                            possible_relations=[], root_cause_confirmed=False, automatic_fail=False)
                clues.append(clue)
                active.append((clue, 2))
            before.append(ref)
    return clues

