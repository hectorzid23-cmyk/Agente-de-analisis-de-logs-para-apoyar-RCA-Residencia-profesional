"""Candidatos de relación basados en reglas verificables."""
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, localcontext
from itertools import groupby

from semana_3.consultas import DETAIL_LIMIT
from semana_3.parser import time_key
from semana_4.resumen import METADATA_TEXT_LIMIT
from semana_5.correlacion import IDENTITY, IDENTITY_ALIASES, SYNTHETIC_FIELDS
from semana_5.correlacion import display_differences, event_reference, observed_value, printed_values

DIAGNOSTIC_TYPES = {"assertion", "scoreboard_mismatch", "tool_error", "tool_warning", "transport_mismatch_report"}
ASSERTION_NAME = r"[A-Za-z_][A-Za-z_0-9$.:/\-]{0,255}"
NATIVE_ASSERTION = re.compile(rf"\bAssertion\s+['\"]?({ASSERTION_NAME})['\"]?\s+failed\b", re.I)
UVM_ASSERTION = re.compile(rf"^['\"]?({ASSERTION_NAME})['\"]?\s+failed\b", re.I)
ASSERTION_IDS = {"ASSERT_FAIL", "ASSERT_FAILED", "ASSERTION_FAIL", "ASSERTION_FAILED", "ASSERTION_VIOLATION"}
TIME_WINDOW_NS = 10
TIME_WINDOW_FS = Decimal(TIME_WINDOW_NS * 1_000_000)
COMPARISON_NAMES = {alias: name for name, aliases in SYNTHETIC_FIELDS.items() for alias in aliases}


def diagnostic_event(event):
    return (event["severity"] in {"UVM_WARNING", "UVM_ERROR", "UVM_FATAL"}
            or not DIAGNOSTIC_TYPES.isdisjoint(event["types"]))


@dataclass
class Candidate:
    relation_type: str
    rule: str
    members: list
    evidence: dict
    confidence: dict
    propagation: dict | None = None
    incident: bool = False

    def data(self, anchors):
        sample = self.members[:DETAIL_LIMIT]
        # Conserva una referencia al ancla incluso si quedó fuera de la primera muestra.
        if not any(event["event_id"] in anchors for event in sample):
            selected = next(event for event in self.members if event["event_id"] in anchors)
            sample = [*sample[:DETAIL_LIMIT - 1], selected]
        evidence = dict(self.evidence)
        if self.relation_type == "signal":
            evidence["occurrences"] = [self.evidence["occurrences"][event["event_id"]] for event in sample]
        return dict(relation_type=self.relation_type, rule=self.rule, members=[event_reference(event) for event in sample],
                    member_total=len(self.members), evidence=evidence, confidence=self.confidence,
                    propagation=self.propagation)


def _signal_groups(occurrences, events_by_id):
    buckets = defaultdict(dict)
    for entry in occurrences:
        event_id = entry["event_id"]
        if event_id is not None:
            buckets[(entry["file_id"], entry["signal_path"])].setdefault(event_id, entry)
    for (_, path), by_event in buckets.items():
        if len(by_event) >= 2:
            yield Candidate("signal", "same_explicit_signal_path",
                            [events_by_id[event_id] for event_id in by_event],
                            dict(signal_path=path, occurrences=by_event),
                            dict(level="high", reason="La misma ruta de señal está etiquetada explícitamente en cada miembro."))


def _assertion_groups(events):
    buckets = defaultdict(list)
    for event in events:
        if "assertion" not in event["types"] or "source_file" not in event or event["source_line"] <= 0:
            continue
        match = NATIVE_ASSERTION.search(event["message"])
        if match is None and event["message_id"] in ASSERTION_IDS:
            match = UVM_ASSERTION.match(event["message"])
        if match is not None:
            buckets[(event["file_id"], match[1], event["source_file"], event["source_line"])].append(event)
    for (_, name, source, line), members in buckets.items():
        if len(members) >= 2:
            evidence = dict(assertion_name=name, source_file=source[:METADATA_TEXT_LIMIT], source_line=line)
            if len(source) > METADATA_TEXT_LIMIT:
                evidence["source_file_truncated"] = True
            yield Candidate("assertion", "same_named_assertion_at_source", members, evidence,
                            dict(level="high", reason="Coinciden el nombre impreso de la assertion y su ubicación fuente."))


def _windows(stamped, distance):
    # Cada ventana compara todos sus miembros con el menor tiempo, sin encadenar intervalos.
    current = []
    with localcontext() as context:
        context.prec = 60
        for time, event in stamped:
            if current and time - current[0][0] > distance:
                yield current
                current = []
            current.append((time, event))
    if current:
        yield current


def _message_time_groups(events, order, epochs):
    buckets = defaultdict(list)
    for event in events:
        stamp = event["time"]
        if stamp is not None and event["message_id"] and event["component"]:
            basis = "raw" if stamp["unit"] is None else "with_unit"
            key = event["file_id"], epochs[event["event_id"]], event["message_id"], event["component"], basis
            buckets[key].append((time_key(stamp["value"], stamp["unit"]), event))
    for (_, epoch, message_id, component, basis), stamped in buckets.items():
        stamped.sort(key=lambda item: item[0])
        if basis == "raw":
            windows = (list(group) for _, group in groupby(stamped, key=lambda item: item[0]))
        else:
            windows = _windows(stamped, TIME_WINDOW_FS)
        for window in windows:
            if len(window) < 2:
                continue
            members = sorted((event for _, event in window), key=lambda event: order[event["event_id"]])
            evidence = dict(message_id=message_id[:METADATA_TEXT_LIMIT], component=component[:METADATA_TEXT_LIMIT],
                            epoch=epoch, time_basis=basis, window_ns=TIME_WINDOW_NS if basis == "with_unit" else None)
            yield Candidate("message_component_time", "same_message_component_and_time_window", members, evidence,
                            dict(level="medium", reason="Coinciden ID, emisor y tiempo comparable en la misma época."))


def _reported_difference(event):
    values = printed_values(event)
    required = (("transaction_id", "tid"), ("field",), ("published",), ("received",))
    report = tuple(observed_value(values, *aliases) for aliases in required)
    if any(value is None or conflict for value, conflict in report):
        return None
    qualifiers = {}
    for name in ("channel", *IDENTITY):
        value, conflict = observed_value(values, *IDENTITY_ALIASES.get(name, (name,)))
        if conflict:
            return None
        if value is not None:
            qualifiers[name] = value
    tid, name, sent, received = (value for value, _ in report)
    name = name.lower()
    return (tid, COMPARISON_NAMES.get(name, name), sent, received), qualifiers


def _transport_groups(records, events, order, epochs):
    candidates = []
    reports = defaultdict(list)
    by_difference = defaultdict(list)
    for event in events:
        if "transport_mismatch_report" not in event["types"]:
            continue
        report = _reported_difference(event)
        if report is not None:
            difference, qualifiers = report
            lookup = event["file_id"], epochs[event["event_id"]], *difference
            reports[lookup].append((event, qualifiers))
    for record in records:
        if record.status not in {"matched", "field_mismatch"}:
            continue
        candidates.append(record)
        monitor, scoreboard = record.monitor[0], record.scoreboard[0]
        for name, sent, received in record.differences:
            lookup = monitor["file_id"], record.key["epoch"], record.key["transaction_id"], name, sent, received
            for report, qualifiers in reports.get(lookup, ()):
                if (scoreboard["log_line_end"] < report["log_line_start"]
                        and all(record.key[key] == value for key, value in qualifiers.items())):
                    by_difference[report["event_id"]].append(record)
    claims = defaultdict(list)
    for event in events:
        eligible = by_difference.get(event["event_id"])
        if eligible and len(eligible) == 1:
            claims[id(eligible[0])].append(event)
    for record in candidates:
        monitor, scoreboard = record.monitor[0], record.scoreboard[0]
        members = [monitor, scoreboard, *claims[id(record)]]
        members.sort(key=lambda event: order[event["event_id"]])
        yield Candidate("transport", "confirmed_monitor_to_scoreboard_pair", members,
                        dict(status=record.status, key=record.key, differences=display_differences(record.differences)),
                        dict(level="high", reason="La identidad y el orden respaldan el tramo publicado y recibido."),
                        dict(from_event_id=monitor["event_id"], to_event_id=scoreboard["event_id"]),
                        incident=record.status == "field_mismatch")


def related_groups(events, occurrences, records, order, epochs, matches):
    events_by_id = {event["event_id"]: event for event in events}
    diagnostics = {event["event_id"] for event in events if diagnostic_event(event) and matches(event)}
    covered_anchors = set()
    selected = []
    rules = (_signal_groups(occurrences, events_by_id), _assertion_groups(events),
             _message_time_groups(events, order, epochs), _transport_groups(records, events, order, epochs))
    for candidates in rules:
        for group in candidates:
            member_ids = {event["event_id"] for event in group.members}
            anchors = diagnostics.intersection(member_ids)
            if group.incident:
                anchors.update(event["event_id"] for event in group.members if matches(event))
            if anchors:
                selected.append((group, anchors))
                covered_anchors.update(anchors)

    selected.sort(key=lambda entry: (order[entry[0].members[0]["event_id"]], entry[0].relation_type))
    uncovered = diagnostics - covered_anchors
    unrelated = [event for event in events if event["event_id"] in uncovered]
    return selected, dict(total=len(unrelated), items=[event_reference(event) for event in unrelated[:DETAIL_LIMIT]])
