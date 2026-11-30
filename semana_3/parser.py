"""Normaliza los registros físicos de una captura de la semana 2."""
import json
import re
from collections import Counter
from decimal import Decimal, localcontext

from semana_2.patrones_ingestion import ASSERTION_FAILURE, FINISH, WATCHDOG_LABEL

SEVERITIES = ("UVM_INFO", "UVM_WARNING", "UVM_ERROR", "UVM_FATAL")
UNITS = {"fs": 0, "ps": 3, "ns": 6, "us": 9, "ms": 12, "s": 15}
NUMBER = r"[0-9]{1,24}(?:\.[0-9]{1,12})?"
TIME = re.compile(rf"(?P<value>{NUMBER})\s*(?P<unit>fs|ps|ns|us|ms|s)?")
LOG_TIME = re.compile(rf"(?:\bTime\s*:\s*|\btime\s*:\s*)({NUMBER}\s*(?:fs|ps|ns|us|ms|s))\b")
PREFIX = re.compile(r"^\s*(?:# ?)?")
HEADER = re.compile(r"^(UVM_INFO|UVM_WARNING|UVM_ERROR|UVM_FATAL|UVM_WATCHDOG)"
                    r"(?:\([^()]+\))?[ \t]+(?![ \t]*:)(.*)$")
LOCATION = re.compile(
    r"^(?:(?P<source>.+)\((?P<line>[0-9]{1,12})\)[ \t]+)?"
    r"@[ \t]*(?P<time>[^:]+):[ \t]*(?P<component>\S+?)[ \t]+\[(?P<id>[^\]]*)\][ \t]*(?P<body>.*)$")
SHORT_HEADER = re.compile(r"^\[([^\]]*)\]\s*(.*)$")
NATIVE_SOURCE = re.compile(r'\bFile\s*:\s*(?:"([^"]+)"|(.+?))\s+Line\s*:?\s*([0-9]{1,12})\b', re.I)
SUMMARY = re.compile(r"^-{3,}\s*UVM Report Summary\s*-{3,}$", re.I)
SUMMARY_ROW = re.compile(r"^(UVM_INFO|UVM_WARNING|UVM_ERROR|UVM_FATAL)\s*:\s*([0-9]{1,18})$")
SEED = re.compile(r"(?:^|\s)(?:-sv_seed\s+|[+-]ntb_random_seed[=\s]+)([0-9]{1,20})(?=\s|$)")
RESULT = re.compile(r"^(?:UVM\s+)?TEST\s+(PASSED|FAILED)$", re.I)
TOOL = re.compile(r"^(?:\*\*\s*)?(?P<level>Error|Fatal|Warning)(?:\s*\([^)]*\))?:|^%(?:Error|Warning)\b", re.I)
NO_START = re.compile(r"^(?:Simulation (?:was not started|did not start)\b|"
                      r"(?:\*\*\s*)?Error:\s*License checkout failed\b)", re.I)
TOOL_TOTAL = re.compile(r"^Errors:\s*([0-9]{1,18})(?=\D|$)", re.I)
MONITOR = re.compile(r"(?:^|[./_\\ -])(?:[a-z0-9]*monitor|mon)(?:$|[.\[_ -])", re.I)
SCOREBOARD = re.compile(r"(?:^|[./_\\ -])(?:[a-z0-9]*score_?board|fpu_sb|scb)(?:$|[.\[_ -])", re.I)
SCORE_TITLE = re.compile(r"^(?:AXI4\s+)?SCOREBOARD SUMMARY$", re.I)
SCORE_FIELD = re.compile(r"^([a-z][a-z ]+?)\s*:\s*([0-9]{1,18})$", re.I)
SCORE_FAILURE = re.compile(r"^(?:MISMATCH\b|FAIL\b[^\r\n]*\b[1-9][0-9]* mismatched\b)", re.I)
TRANSACTION = {
    "MON_PUBLISH": ("monitor_publish", None),
    "SCB_RECEIVE": ("scoreboard_receive", None),
    "FPU_MONITOR_REQ": ("monitor_publish", "req"),
    "FPU_MONITOR_RSP": ("monitor_publish", "rsp"),
    "FPU_SB_REQ": ("scoreboard_receive", "req"),
    "FPU_SB_RSP": ("scoreboard_receive", "rsp"),
}
FIELD = re.compile(r"\b([A-Za-z_][A-Za-z_0-9]*)\s*=\s*([^\s,]+)")
COLON_FIELD = re.compile(r"\b(addr(?:ess)?|data|tid|transaction_id|channel|interface|direction|strb|resp)"
                         r"\s*:\s*([^\s,|]+)", re.I)
MAX_BLOCK_LINES = 64


def time_value(literal):
    if literal and (match := TIME.fullmatch(literal.strip())):
        return dict(value=match["value"], unit=match["unit"], literal=literal.strip())
    return None


def time_key(value, unit):
    amount = Decimal(value)
    if unit is None:
        return amount
    with localcontext() as context:
        context.prec = 36
        return amount.scaleb(UNITS[unit])


def content(text):
    return PREFIX.sub("", text, count=1).lstrip()


def reference(row):
    return {key: row[key] for key in ("file_id", "log_file", "log_line_start", "log_line_end")}


def outcome(text, message_id):
    marker = text.strip(" \t*")
    if match := RESULT.fullmatch(marker):
        return "test_pass" if match[1].upper() == "PASSED" else "test_fail"
    if message_id == "RESULT" and re.match(r"SUCCESS\b", marker, re.I):
        return "test_pass"
    return None


def transaction_fields(message):
    fields = {key.lower(): value for key, value in FIELD.findall(message)}
    for key, value in COLON_FIELD.findall(message):
        fields.setdefault(key.lower(), value)
    return fields


def classify(text):
    header = HEADER.fullmatch(text)
    # Standalone watchdog counters follow the aggregate convention.
    if header and (header[1] != "UVM_WATCHDOG" or WATCHDOG_LABEL.match(text)):
        label, payload = header.groups()
        return "header", label, payload
    if WATCHDOG_LABEL.match(text):
        return "watchdog", None, text
    if outcome(text, None):
        return "result", None, text
    if FINISH.match(text):
        return "finish", None, text
    if NO_START.match(text):
        return "simulation_not_started", None, text
    if TOOL.match(text):
        return "tool", None, text
    if ASSERTION_FAILURE.search(text) and re.match(r"^ASSERT(?:ION)?(?:\b|_)", text, re.I):
        return "assertion", None, text
    if re.match(r"^ECALL instruction detected\b", text):
        return "simulation_marker", None, text
    return None


def accepts_continuation(pending, row, text):
    kind, _, payload = pending["classification"]
    rows = pending["rows"]
    if len(rows) >= MAX_BLOCK_LINES or not text:
        return False
    if kind == "header":
        loc = LOCATION.match(payload)
        if len(rows) == 1 and loc and not loc["body"].strip() and outcome(text, None):
            return True
        if loc and SCOREBOARD.search(loc["component"]) and not loc["body"].strip():
            return bool(SCORE_TITLE.match(text) or SCORE_FIELD.match(text) or re.fullmatch(r"={3,}", text))
    if kind in {"tool", "finish"}:
        return bool(re.match(r"^(?:Time\s*:|while loading\b|File\s*:|Instance\s*:)", text, re.I))
    if kind == "header":
        body = row["texto_original"].lstrip()
        # A continuación de UVM se conserva texto indentado dentro del mismo bloque.
        return bool(re.match(r"^#[ \t]{2,}\S|^[ \t]+\S", row["texto_original"])
                    and not body.startswith(("---", "=="))
                    and not re.match(r"^(?:[-=*#]{3,}|Time\s*:|\[)", text))
    return False


def make_event(pending, test_name, seed):
    kind, label, payload = pending["classification"]
    first, *rest = pending["rows"]
    event = reference(first)
    event["log_line_end"] = pending["rows"][-1]["log_line_end"]
    event.update(event_id="E:" + first["event_id"], line_event_id=first["event_id"],
                 test_name=test_name, seed=seed, severity=label if label in SEVERITIES else None,
                 types=[], time=None, message_id=None, component=None)
    location = LOCATION.fullmatch(payload) if kind == "header" else None
    if location:
        payload = location["body"]
        event.update(component=location["component"], message_id=location["id"].strip(),
                     time=time_value(location["time"]))
        if location["source"]:
            event.update(source_file=location["source"], source_line=int(location["line"]))
    elif kind == "header" and (short := SHORT_HEADER.fullmatch(payload)):
        event["message_id"], payload = short.groups()
        event["message_id"] = event["message_id"].strip()
    tails = [content(row["texto_original"]) for row in rest]
    message = "\n".join(line.rstrip() for line in [payload, *tails]).strip()
    types = event["types"]
    if kind == "header" and event["severity"]:
        types.append("uvm_message")
    if label == "UVM_WARNING":
        types.append("warning")
    if kind == "watchdog" or label == "UVM_WATCHDOG" or event["message_id"] == "UVM_WATCHDOG":
        types.append("watchdog")
    if event["message_id"] == "RNTST":
        types.append("test_start")
    if result := outcome(message, event["message_id"]):
        types.append(result)
    if kind == "assertion" or (kind in {"header", "tool"} and (
            ASSERTION_FAILURE.search(message) or ASSERTION_FAILURE.search(event["message_id"] or ""))):
        types.append("assertion")
    if kind == "tool" and "assertion" not in types:
        types.append("tool_warning" if "warning" in TOOL.match(payload)[0].lower() else "tool_error")
    if kind in {"finish", "simulation_marker", "simulation_not_started"}:
        types.append(kind)
    if not event["time"] and kind in {"tool", "finish"} and (match := LOG_TIME.search(message)):
        event["time"] = time_value(match[1])
    if kind in {"tool", "assertion", "finish"} and (match := NATIVE_SOURCE.search(message)):
        event.update(source_file=match[1] or match[2], source_line=int(match[3]))

    if txn := TRANSACTION.get(event["message_id"]):
        role, channel = txn
        fields = transaction_fields(message)
        types.append(role)
        event["transaction"] = dict(transaction_id=fields.get("transaction_id", fields.get("tid")),
                                    channel=fields.get("channel", channel),
                                    interface=fields.get("interface"), direction=fields.get("direction"),
                                    fields=fields)
    elif kind == "header":
        source_name = re.split(r"[/\\]", event.get("source_file", ""))[-1]
        locations = (event["component"] or "", source_name)
        message_id = event["message_id"] or ""
        # Un ID puede mencionar a otro componente. Tiene menor prioridad que el emisor.
        if any(SCOREBOARD.search(value) for value in locations):
            types.append("scoreboard_message")
        elif any(MONITOR.search(value) for value in locations):
            types.append("monitor_message")
        elif SCOREBOARD.search(message_id):
            types.append("scoreboard_message")
        elif MONITOR.search(message_id):
            types.append("monitor_message")
        if "scoreboard_message" in types:
            if any(SCORE_TITLE.match(line) for line in [payload.strip(), *tails]):
                types.append("scoreboard_summary")
                event["scoreboard_counts"] = {m[1].lower(): int(m[2]) for line in tails
                                              if (m := SCORE_FIELD.fullmatch(line.strip()))}
            if (SCORE_FAILURE.match(message) or
                    event.get("scoreboard_counts", {}).get("mismatched beats", 0) > 0):
                types.append("scoreboard_mismatch")
        if "scoreboard_message" in types or "monitor_message" in types:
            if fields := transaction_fields(message):
                event["observed_fields"] = fields
    if event["message_id"] == "TRANSPORT_MISMATCH":
        types.append("transport_mismatch_report")

    clues = [item for item in ("warning", "watchdog") if item in types]
    if clues:
        event["diagnostic_clues"] = ["UVM_WARNING" if item == "warning" else "UVM_WATCHDOG" for item in clues]
    fragment = "\n".join(row["texto_original"] for row in pending["rows"])
    event.update(message=message, fragment=fragment[:500], fragment_truncated=len(fragment) > 500)
    return event


def parse_file(rows, test_name, *, expected_lines, expected_id, log_file):
    """Consume un índice JSONL y conserva separados los mensajes y los agregados."""
    events, summaries, tool_totals, seeds, unscoped = [], [], [], [], []
    pending = None
    summary = None
    observed = Counter()
    after_summary = Counter()
    timed_without_unit = 0

    def flush():
        nonlocal pending, timed_without_unit
        if pending is None:
            return
        event = make_event(pending, test_name, None)
        events.append(event)
        severity = event["severity"]
        if severity:
            observed[severity] += 1
            if summaries:
                after_summary[severity] += 1
        if event["time"] and event["time"]["unit"] is None:
            timed_without_unit += 1
        pending = None

    file_id = expected_id.split(":")[1]
    line_number = 0
    for line_number, raw in enumerate(rows, 1):
        row = json.loads(raw)
        if (row["event_id"] != f"{expected_id}:{line_number}" or row["log_file"] != log_file
                or row["file_id"] != file_id
                or row["log_line_start"] != line_number or row["log_line_end"] != line_number):
            raise ValueError("Referencia física inesperada.")
        if row.get("decoding_lossy"):
            flush()
            if summary is not None:
                summary["interrupted"] = True
            summary = None
            continue
        text = content(row["texto_original"]).rstrip()
        if SUMMARY.fullmatch(text):
            flush()
            carrier = bool(events and events[-1]["message_id"] == "UVM/REPORT/SERVER"
                           and events[-1]["log_line_end"] == row["log_line_start"] - 1)
            before = {severity: observed[severity] for severity in SEVERITIES}
            if carrier and events[-1]["severity"] == "UVM_INFO":
                before["UVM_INFO"] -= 1
            summary = dict(reference(row), observed_before_summary=before, rows=[], interrupted=False)
            summaries.append(summary)
            continue
        if match := SUMMARY_ROW.fullmatch(text):
            flush()
            item = dict(reference(row), severity=match[1], count=int(match[2]))
            if summary is not None:
                summary["rows"].append(item)
                summary["log_line_end"] = row["log_line_end"]
            else:
                unscoped.append(item)
            continue
        if text and text.lower() != "** report counts by severity":
            summary = None
        if match := TOOL_TOTAL.match(text):
            tool_totals.append(dict(reference(row), count=int(match[1])))
        if not HEADER.match(text):
            for match in SEED.finditer(text):
                seeds.append(dict(reference(row), value=match[1]))
        found = classify(text)
        if (pending and (not found or found[0] == "result")
                and accepts_continuation(pending, row, text)):
            pending["rows"].append(row)
            continue
        flush()
        if found:
            pending = dict(classification=found, rows=[row])
    if line_number != expected_lines:
        raise ValueError("El número de líneas no coincide con el manifiesto.")
    flush()
    return dict(events=events, summaries=summaries, tool_totals=tool_totals, unscoped=unscoped,
                seeds=seeds, after_summary=dict(after_summary), timed_without_unit=timed_without_unit)
