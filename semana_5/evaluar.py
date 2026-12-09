"""Contrasta las consultas de semana 5 con anotaciones previas independientes."""
import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from semana_2.ingestion import ingest_log
from semana_3.consultas import RunIndex
from semana_5.consultas import correlate_monitor_scoreboard, group_related_events


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ANNOTATIONS = HERE / "anotaciones.json"
EXTERNAL_CASES = {
    "uvm_projects_vivado": "AkarshSri34__Adder-Verification-using-UVM",
    "uvm_projects_vivado_variants": "AkarshSri34__Adder-Verification-using-UVM__test__low",
}
UVM_ERROR_LINE = re.compile(rb"^\s*#?\s*UVM_ERROR\s+(?!\s*:)[^\s:]")
ANCHOR_TYPES = {"assertion", "tool_error", "tool_warning", "scoreboard_mismatch", "transport_mismatch_report"}


def digest(content):
    return hashlib.sha256(content).hexdigest()


def require(condition, note):
    if not condition:
        raise ValueError(note)


@dataclass
class Capture:
    response: dict
    originals: list
    offset: int
    storage: Path

    @property
    def run_id(self):
        return self.response["run_id"]

    def physical_line(self, ref):
        start = ref["log_line_start"]
        end = ref["log_line_end"]
        prov, = self.response["provenance"]
        require((ref["file_id"], ref["log_file"]) == (prov["file_id"], prov["log_file"]),
                f"Archivo de referencia inesperado en {ref}")
        require(1 <= start <= end <= len(self.originals), f"Líneas fuera de captura en {ref}")
        require(ref["event_id"] == f"E:{self.run_id}:{prov['file_id']}:{start}",
                f"ID semántico incongruente en {ref}")
        return start + self.offset


def capture_path(path, allowed_root, storage, *, offset=0, known_truncated=False):
    source = allowed_root / path
    raw = source.read_bytes()
    capture = ingest_log(path, allowed_root=allowed_root, storage=storage,
                         metadata={"known_truncated": known_truncated})
    require(capture["status"] in {"ok", "partial"}, f"Captura inválida de {path}: {capture['warnings']}")
    provenance, = capture["provenance"]
    require(provenance["sha256"] == digest(raw) == digest(source.read_bytes()),
            f"Hash de captura distinto del original de {path}")
    lines = raw.splitlines()
    require(len(lines) == provenance["line_count"], f"Número de líneas inesperado en {path}")
    return Capture(capture, lines, offset, storage)


def capture_annotated(case, fixtures, work):
    storage = work / "capturas"
    if "fixture" in case:
        path = work / (case["id"] + ".log")
        path.write_bytes(("\n".join(fixtures[case["fixture"]]) + "\n").encode("utf-8"))
        return capture_path(path, work, storage, known_truncated=case.get("known_truncated", False))
    path = ROOT / case["source"]
    if "excerpt" in case:
        initial = path.read_bytes()
        start, end = case["excerpt"]
        excerpt = work / (case["id"] + ".log")
        excerpt.write_bytes(b"".join(initial.splitlines(keepends=True)[start - 1:end]))
        result = capture_path(excerpt, work, storage, offset=start - 1, known_truncated=True)
        require(path.read_bytes() == initial, f"Cambió el original de {case['id']}")
        return result
    return capture_path(path, ROOT, storage)


def collect(capture, query, items_key, filters=None, limit=20):
    items, cursors = [], set()
    cursor = None
    while True:
        response = query(capture.run_id, filters, storage=capture.storage, limit=limit, cursor=cursor)
        require(response["status"] in {"ok", "partial"} and response["data"] is not None,
                f"Consulta no disponible en {capture.run_id}: {response['warnings']}")
        page = response["data"]
        items.extend(page[items_key])
        cursor = page["next_cursor"]
        if cursor is None:
            require(page["total_matches"] == len(items), "El total no coincide con las páginas recibidas.")
            return response, items
        require(cursor not in cursors, "Cursor repetido.")
        cursors.add(cursor)


def counter_measure(correct, total):
    return {"numerator": correct, "denominator": total, "value": correct / total if total else None}


def correlation_case(case, capture):
    response, records = collect(capture, correlate_monitor_scoreboard, "records")
    data = response["data"]
    expected = Counter((status, tuple(left), tuple(right)) for status, left, right in case["records"])
    obtained = Counter()
    actual_differences = []
    for record in records:
        sides = [tuple(sorted(capture.physical_line(ref) for ref in record[role]))
                 for role in ("monitor", "scoreboard")]
        obtained[(record["status"], *sides)] += 1
        actual_differences.extend([diff["field"], diff["monitor"], diff["scoreboard"]]
                                  for diff in record["differences"])
    for ref in data["closure"]["evidence"]:
        capture.physical_line(ref)
    return dict(id=case["id"], source=case.get("source"), excerpt=case.get("excerpt"),
                capture_status=response["status"], global_expected=case["global"], global_observed=data["status"],
                global_correct=data["status"] == case["global"],
                classifications_exact=sum((expected & obtained).values()),
                classifications_expected=sum(expected.values()), classifications_observed=sum(obtained.values()),
                classifications_omitted=list((expected - obtained).elements()),
                classifications_unexpected=list((obtained - expected).elements()),
                differences_expected=case.get("differences", []), differences_observed=actual_differences,
                references_checked=sum(len(left) + len(right) for _, left, right in obtained.elements()))


def group_case(case, capture):
    response, groups = collect(capture, group_related_events, "groups")
    expected = Counter((relation, tuple(lines)) for relation, lines in case["positive"])
    expected_arrows = set(map(tuple, case.get("propagation", [])))
    universe = set(case["universe"])
    obtained = Counter()
    arrows = set()
    outside = []
    truncated = []
    for group in groups:
        members = {ref["event_id"]: capture.physical_line(ref) for ref in group["members"]}
        signature = group["relation_type"], tuple(sorted(members.values()))
        if group.get("member_total", len(members)) != len(members):
            truncated.append(dict(type=signature[0], lines=signature[1], total=group["member_total"]))
            continue
        if all(line in universe for line in members.values()):
            obtained[signature] += 1
            if group["propagation"] is not None:
                arrow = group["propagation"]
                arrows.add((members[arrow["from_event_id"]], members[arrow["to_event_id"]]))
        else:
            outside.append(signature)
    false_positives = obtained - expected
    partial = [signature for signature in false_positives.elements()
               if any(kind == signature[0] and set(lines).intersection(signature[1])
                      for kind, lines in expected)]
    unrelated_in_run = sorted(capture.physical_line(ref) for ref in response["data"]["unrelated"]["items"])
    grouped_in_window = {line for _, lines in obtained for line in lines}
    grouped_across_window = {line for _, lines in outside for line in lines if line in universe}
    return dict(id=case["id"], source=case.get("source"), universe=case["universe"],
                predicted_exact=sum((obtained & expected).values()), predicted_adjudicated=sum(obtained.values()),
                expected_positives=sum(expected.values()), false_positives=list(false_positives.elements()),
                partial_matches=partial, omissions=list((expected - obtained).elements()),
                outside_universe=outside, truncated=truncated,
                explicit_negatives=case["explicit_negatives"],
                unrelated_expected_in_window=case.get("unrelated", []),
                unrelated_observed_in_window=sorted(universe - grouped_in_window),
                unrelated_observed_in_run=unrelated_in_run,
                only_related_across_window=sorted(grouped_across_window - grouped_in_window),
                propagation_expected=sorted(expected_arrows), propagation_observed=sorted(arrows))


def map_annotated_events(manual_events, indexed):
    mapped = {}
    for manual in manual_events:
        start, end = manual["log_line_start"], manual["log_line_end"]
        overlaps = [event for event in indexed if event["log_line_start"] <= end and event["log_line_end"] >= start]
        exact = [event for event in overlaps if (event["log_line_start"], event["log_line_end"]) == (start, end)]
        candidates = exact or overlaps
        mapped[manual["event_id"]] = (manual, candidates[0] if len(candidates) == 1 else None, len(candidates))
    return mapped


def compare_manual_groups(annotation, capture):
    indexed = RunIndex(capture.run_id, storage=capture.storage).events
    mapped = map_annotated_events(annotation["eventos"], indexed)
    covered = {event["event_id"] for _, event, _ in mapped.values() if event is not None}
    _, groups = collect(capture, group_related_events, "groups")
    proposed = []
    for group in groups:
        members = {ref["event_id"] for ref in group["members"]}
        proposed.append((members, dict(type=group["relation_type"],
                                       lines=sorted(capture.physical_line(ref) for ref in group["members"]),
                                       member_total=group.get("member_total", len(members)),
                                       outside_annotated_events=len(members - covered))))
    relations = []
    for manual in annotation["relaciones"]:
        trace = []
        anchors = []
        manual_ids = set()
        for identity in manual["miembros"]:
            source, event, candidates = mapped[identity]
            segment = [source["log_line_start"], source["log_line_end"]]
            if event is None:
                mapping = "ambiguous_interval" if candidates else "not_indexed"
                trace.append(dict(id=identity, annotated_interval=segment, mapping=mapping))
                continue
            event_interval = [event["log_line_start"], event["log_line_end"]]
            trace.append(dict(id=identity, annotated_interval=segment, indexed_interval=event_interval,
                              mapping="exact_interval" if segment == event_interval else "unambiguous_overlap"))
            manual_ids.add(event["event_id"])
            if (event["severity"] in {"UVM_WARNING", "UVM_ERROR", "UVM_FATAL"}
                    or ANCHOR_TYPES.intersection(event["types"])):
                anchors.append(identity)
        exact_groups = [item for ids, item in proposed
                        if ids == manual_ids and len(ids) == item["member_total"] and len(ids) >= 2]
        partial_groups = [item for ids, item in proposed if len(ids & manual_ids) >= 2 and item not in exact_groups]
        missing = any(item["mapping"] in {"not_indexed", "ambiguous_interval"} for item in trace)
        if not anchors:
            comparison = "no_eligible_anchor"
        elif missing:
            comparison = "incompletely_indexed"
        elif exact_groups:
            comparison = "exact_members"
        elif partial_groups:
            comparison = "partial_members"
        else:
            comparison = "omitted"
        relations.append(dict(id=manual["relation_id"], manual_type=manual["tipo"],
                              manual_evidence=manual["evidencia"], mapping=trace, eligible_anchors=anchors,
                              comparison=comparison, exact_groups=exact_groups if not missing else [],
                              partial_groups=partial_groups + (exact_groups if missing else [])))
    return dict(relations=relations, proposals=[item for _, item in proposed],
                proposals_outside_manual_coverage=[item for _, item in proposed if item["outside_annotated_events"]])


def evaluate_week_1(work):
    rows = []
    for path in sorted((ROOT / "semana_1/etiquetas").glob("C*.json")):
        annotation = json.loads(path.read_bytes())
        source = (path.parent / annotation["fuente"]["log_file"]).resolve()
        capture = capture_path(source, ROOT, work / "capturas")
        response, _ = collect(capture, correlate_monitor_scoreboard, "records")
        status = response["data"]["status"]
        expected = annotation["observabilidad_monitor_scoreboard"]["estado_global"]
        rows.append(dict(id=annotation["case_id"], source=source.relative_to(ROOT).as_posix(),
                         expected=expected, observed=status, annotated_events=len(annotation["eventos"]),
                         global_correct=status == expected, groups=compare_manual_groups(annotation, capture)))
    return rows


def vivado_samples(work):
    external = Path(os.environ.get("RCA_DATOS_EXTERNOS", ROOT.parent / "Archivos-adicionales-residencia")).resolve()
    if os.name == "nt" and not str(external).startswith("\\\\?\\"):
        external = Path("\\\\?\\" + str(external))
    rows = []
    for dataset, case_name in EXTERNAL_CASES.items():
        folder = external / dataset
        index = folder / "indice_logs.json"
        if not index.is_file():
            rows.append(dict(dataset=dataset, status="unavailable", reason="Índice Vivado no disponible."))
            continue
        case = next(item for item in json.loads(index.read_bytes())["cases"] if item["test"] == case_name)
        sample = next(item for item in case["logs"] if item["path"].endswith("/xsim.log"))
        capture = capture_path(sample["path"], folder, work / "capturas", known_truncated=sample["known_truncated"])
        file_sha = capture.response["provenance"][0]["sha256"]
        require(sample["sha256"] == file_sha, f"Hash distinto del índice Vivado de {dataset}")
        correlation, records = collect(capture, correlate_monitor_scoreboard, "records")
        related, groups = collect(capture, group_related_events, "groups")
        for record in records:
            for ref in record["monitor"] + record["scoreboard"]:
                capture.physical_line(ref)
        members = [ref for group in groups for ref in group["members"]]
        refs = [*members, *related["data"]["unrelated"]["items"]]
        observed = {capture.physical_line(ref) for ref in refs}
        expected = set()
        for number, line in enumerate(capture.originals, 1):
            if UVM_ERROR_LINE.match(line):
                try:
                    line.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                expected.add(number)
        require(expected and expected.issubset(observed),
                f"Evidencia UVM_ERROR sin referencia válida en {dataset}: {sorted(expected - observed)}")
        require(digest((folder / sample["path"]).read_bytes()) == file_sha, f"Cambió el original de {dataset}")
        rows.append(dict(dataset=dataset, source=sample["path"], sha256=file_sha, status="verified",
                         capture_status=capture.response["status"], observed=correlation["data"]["status"],
                         groups=len(groups), unrelated=related["data"]["unrelated"]["total"],
                         uvm_error_lines_checked=sorted(expected)))
    return rows


def evaluate(work):
    raw = ANNOTATIONS.read_bytes()
    annotations = json.loads(raw)
    fixtures = annotations["fixtures"]
    correlation = [correlation_case(case, capture_annotated(case, fixtures, work))
                   for case in annotations["correlation"]]
    groups = [group_case(case, capture_annotated(case, fixtures, work)) for case in annotations["groups"]]
    exact = sum(item["classifications_exact"] for item in correlation)
    exact_groups = sum(item["predicted_exact"] for item in groups)
    return dict(annotation_sha256=digest(raw), method=annotations["method"],
                correlation=dict(global_accuracy=counter_measure(sum(item["global_correct"] for item in correlation),
                                                                 len(correlation)),
                                 classification_accuracy=counter_measure(exact, sum(item["classifications_expected"]
                                                                                   for item in correlation)),
                                 classification_precision=counter_measure(exact, sum(item["classifications_observed"]
                                                                                    for item in correlation)),
                                 references_checked=sum(item["references_checked"] for item in correlation),
                                 cases=correlation),
                grouping=dict(precision=counter_measure(exact_groups, sum(item["predicted_adjudicated"] for item in groups)),
                              recall=counter_measure(exact_groups, sum(item["expected_positives"] for item in groups)),
                              windows=groups),
                week_1=evaluate_week_1(work), vivado=vivado_samples(work))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE / "informe_evaluacion.json")
    args = parser.parse_args(argv)
    with TemporaryDirectory(dir=HERE) as work:
        report = evaluate(Path(work))
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
