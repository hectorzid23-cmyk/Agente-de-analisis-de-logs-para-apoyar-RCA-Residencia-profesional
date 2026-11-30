"""Resultado funcional y contraste de resúmenes con evidencia auditable."""
from collections import defaultdict

from semana_3.parser import SEVERITIES

EVIDENCE_LIMIT = 5
INCOMPLETE = {"decode_error", "decode_replacement", "known_truncated", "test_name_conflict", "empty_content"}


def reconcile(parsed):
    reports = []
    for summary in parsed["summaries"]:
        grouped = defaultdict(list)
        for row in summary["rows"]:
            grouped[row["severity"]].append(row)
        declared = {severity: rows[0]["count"] for severity, rows in grouped.items() if len(rows) == 1}
        observed = summary["observed_before_summary"]
        deltas = {severity: declared[severity] - observed[severity] for severity in declared}
        if (set(declared) != set(SEVERITIES) or len(parsed["summaries"]) > 1
                or parsed["after_summary"] or summary["interrupted"]):
            status = "ambiguous"
        else:
            status = "discrepancy" if any(deltas.values()) else "matched"
        reports.append(dict(file_id=summary["file_id"], log_file=summary["log_file"],
                            log_line_start=summary["log_line_start"], log_line_end=summary["log_line_end"],
                            status=status, declared=declared, observed_before_summary=observed,
                            delta_declared_minus_observed=deltas, rows=summary["rows"][:20],
                            row_count=len(summary["rows"]), missing=sorted(set(SEVERITIES) - grouped.keys()),
                            repeated=sorted(severity for severity, rows in grouped.items() if len(rows) > 1),
                            observed_after_first_summary=parsed["after_summary"],
                            interrupted=summary["interrupted"]))
    return reports


def decide(events, files, capture_warnings):
    types = defaultdict(list)
    explicit = []
    for event in events:
        for tag in event["types"]:
            types[tag].append(event)
        if (event["severity"] in ("UVM_ERROR", "UVM_FATAL") or
                (event["severity"] == "UVM_INFO" and "scoreboard_mismatch" in event["types"])):
            explicit.append(event)

    def decision(result, code, evidence=()):
        return dict(result=result, reason_code=code, evidence_count=len(evidence),
                    evidence=[{k: e[k] for k in ("event_id", "file_id", "log_file",
                                                 "log_line_start", "log_line_end") if k in e}
                              for e in evidence[:EVIDENCE_LIMIT]])

    if explicit:
        return decision("FAIL", "explicit_uvm_or_scoreboard_failure", explicit)

    positives = []
    for parsed in files:
        for summary, report in zip(parsed.get("summaries", []), parsed["reports"]):
            positives.extend(row for row in summary["rows"]
                             if row["severity"] in {"UVM_ERROR", "UVM_FATAL"}
                             and report["declared"].get(row["severity"], 0) > 0)
    if positives:
        return decision("FAIL", "positive_uvm_summary", positives)

    passes, fails = types["test_pass"], types["test_fail"]
    no_start = types["simulation_not_started"] and not types["test_start"]
    if no_start and not (passes or fails):
        return decision("INDETERMINADO", "simulation_not_started", types["simulation_not_started"])
    if types["tool_error"]:
        return decision("FAIL", "explicit_tool_error", types["tool_error"])
    assertion_files = {event["file_id"] for event in types["assertion"]}
    tool_totals = [row for parsed in files for row in parsed["tool_totals"]
                   if row["count"] and row["file_id"] not in assertion_files]
    if tool_totals:
        return decision("FAIL", "positive_tool_error_count", tool_totals)
    if passes and fails:
        return decision("INDETERMINADO", "conflicting_test_markers", passes + fails)
    if fails:
        return decision("FAIL", "explicit_test_failure", fails)
    if no_start:
        return decision("INDETERMINADO", "simulation_not_started", types["simulation_not_started"])
    if types["assertion"]:
        return decision("INDETERMINADO", "assertion_requires_review", types["assertion"])
    if any(warning["code"] in INCOMPLETE for warning in capture_warnings):
        return decision("INDETERMINADO", "incomplete_capture")
    if not passes:
        return decision("INDETERMINADO", "missing_success_marker", types["finish"])
    if len(files) != 1:
        return decision("INDETERMINADO", "multiple_files_scope_unconfirmed", passes + types["finish"])
    if len(types["test_start"]) > 1:
        return decision("INDETERMINADO", "multiple_test_starts", types["test_start"])
    if not types["finish"] or passes[-1]["log_line_end"] >= types["finish"][-1]["log_line_start"]:
        return decision("INDETERMINADO", "missing_finish_after_success", passes)
    if any(row["count"] and row["severity"] in {"UVM_ERROR", "UVM_FATAL"}
           for parsed in files for row in parsed["unscoped"]):
        return decision("INDETERMINADO", "unscoped_uvm_error_total")
    if any(report["status"] == "ambiguous" for parsed in files for report in parsed["reports"]):
        return decision("INDETERMINADO", "ambiguous_uvm_summary")
    return decision("PASS", "success_then_finish", [passes[-1], types["finish"][-1]])
