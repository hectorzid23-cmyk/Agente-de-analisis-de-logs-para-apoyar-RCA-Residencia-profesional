"""Aceptación de comparación, instrumentación y muestras Vivado de la semana 6."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from semana_2.ingestion import ingest_log
from semana_3.consultas import count_events, search_events
from semana_6.consultas import compare_runs, suggest_instrumentation


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REAL = ROOT / "pruebas_archivos_reales_logs"
SOURCES = {"uvm_projects_vivado": "vivado_original", "uvm_projects_vivado_variants": "vivado_variantes"}
FUNCTIONAL = ROOT / "pruebas_funcionales_logs/casos"
AXI4 = ROOT / "pruebas_funcionales_logs/referencias_reales"


class Week6Tests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=HERE)
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.storage = self.work / "capturas"

    def capture(self, path, **metadata):
        response = ingest_log(path, allowed_root=path.parent, storage=self.storage, metadata=metadata)
        self.assertIn(response["status"], {"ok", "partial"}, response["warnings"])
        return response["run_id"]

    def fixture(self, content, **metadata):
        source = self.work / "run.log"
        source.write_bytes(content.encode("utf-8"))
        return self.capture(source, **metadata)

    def event(self, run, **filters):
        response = search_events(run, filters, storage=self.storage)
        event, = response["data"]["events"]
        return event

    def compare(self, base, new, filters=None, **pagination):
        result = compare_runs(base, new, filters, storage=self.storage, **pagination)
        self.assertIn(result["status"], {"ok", "partial"}, result["warnings"])
        self.assertIsNotNone(result["data"], result["warnings"])
        self.assertEqual(result["run_id"], new)
        self.assertEqual((result["query"]["base_run_id"], result["query"]["new_run_id"]), (base, new))
        return result["data"]

    def suggest(self, run, event, question):
        result = suggest_instrumentation(run, event["event_id"], question, storage=self.storage)
        self.assertIn(result["status"], {"ok", "partial"}, result["warnings"])
        data = result["data"]
        self.assertEqual(data["event"]["event_id"], event["event_id"])
        self.assertEqual(data["question"], question)
        self.assertTrue(data["suggestions"])
        for item in data["suggestions"]:
            for key in ("code", "missing_evidence", "instrumentation_point", "recommendation", "justification"):
                self.assertTrue(item[key], (key, item))
            self.assertTrue(item["evidence"])
            for ref in item["evidence"]:
                self.assertEqual(ref["event_id"], f"E:{run}:{ref['file_id']}:{ref['log_line_start']}")
                self.assertGreaterEqual(ref["log_line_end"], ref["log_line_start"])
        return {item["code"]: item for item in data["suggestions"]}

    def test_compare_persistence_additions_and_removals_after_time_and_line_shifts(self):
        base = self.fixture("UVM_WARNING env.sv(35) @ 10 ns: env.mon [KEEP] sample ignored\n"
                            "UVM_ERROR env.sv(39) @ 11 ns: env.mon [OLD] data mismatch\n")
        new = self.fixture("output header\n\n"
                           "UVM_WARNING env.sv(35) @ 220 ns: env.mon [KEEP] sample ignored\n"
                           "UVM_FATAL env.sv(40) @ 300 ns: env.mon [NEW] missing configuration\n")
        data = self.compare(base, new)
        self.assertEqual(data["counts"], {"persistent": 1, "new": 1, "disappeared": 1,
                                          "changed": 0, "ambiguous": 0})
        self.assertEqual(data["total_matches"], 3)
        records = {record["status"]: record for record in data["records"]}
        keep = records["persistent"]
        self.assertEqual(keep["before"][0]["event_id"], f"E:{base}:F0001:1")
        self.assertEqual(keep["after"][0]["event_id"], f"E:{new}:F0001:3")
        self.assertEqual(keep["before"][0]["time"]["literal"], "10 ns")
        self.assertEqual(keep["after"][0]["time"]["literal"], "220 ns")
        self.assertEqual(records["new"]["before"], [])
        self.assertEqual(records["new"]["after"][0]["message_id"], "NEW")
        self.assertEqual(records["disappeared"]["before"][0]["message_id"], "OLD")
        self.assertEqual(records["disappeared"]["after"], [])
        self.assertEqual(data["base"]["counts"]["by_severity"]["UVM_ERROR"], 1)
        self.assertEqual(data["new"]["counts"]["by_severity"]["UVM_FATAL"], 1)
        self.assertEqual(data["base"]["counts"]["by_type"]["warning"], 1)
        deltas = data["count_deltas"]
        self.assertEqual(deltas["total_matches"], 0)
        self.assertEqual(deltas["by_severity"]["UVM_ERROR"], -1)
        self.assertEqual(deltas["by_severity"]["UVM_FATAL"], 1)

    def test_compare_transaction_payload_and_filtered_severity_change(self):
        before = ("UVM_INFO @ 6 ns: env.monitor [MON_PUBLISH] "
                  "channel=req direction=write tid=17 occurrence=1 segment=0 data=0x2a\n"
                  "UVM_WARNING @ 7 ns: env.check [LEVEL] first sample\n")
        after = before.replace("data=0x2a", "data=0x2b").replace("UVM_WARNING", "UVM_ERROR")
        base = self.fixture(before)
        new = self.fixture(after)
        data = self.compare(base, new)
        self.assertEqual(data["counts"]["changed"], 2)
        monitor, = self.compare(base, new, {"message_id": "MON_PUBLISH"})["records"]
        self.assertEqual(monitor["status"], "changed")
        self.assertIn({"field": "data", "before": "0x2a", "after": "0x2b"}, monitor["differences"])
        self.assertEqual(data["count_deltas"]["by_type"]["warning"], -1)
        for severity in ("UVM_WARNING", "UVM_ERROR"):
            with self.subTest(severity=severity):
                filtered = self.compare(base, new, {"severity": severity})
                level, = filtered["records"]
                self.assertEqual(level["status"], "changed")
                self.assertEqual(level["before"][0]["severity"], "UVM_WARNING")
                self.assertEqual(level["after"][0]["severity"], "UVM_ERROR")

    def test_compare_repeated_identity_is_ambiguous_and_same_capture_is_stable(self):
        repeated = ("UVM_WARNING @ 1 ns: top.monitor [RETRY] first attempt\n"
                    "UVM_WARNING @ 2 ns: top.monitor [RETRY] second attempt\n")
        base = self.fixture(repeated)
        new = self.fixture(repeated.replace("attempt", "sample"))
        data = self.compare(base, new)
        ambiguous, = data["records"]
        self.assertEqual(ambiguous["status"], "ambiguous")
        self.assertEqual((ambiguous["before_total"], ambiguous["after_total"]), (2, 2))
        self.assertEqual(data["counts"]["changed"], 0)
        same = self.compare(base, base)
        self.assertEqual(same["counts"]["persistent"], 2)
        for record in same["records"]:
            self.assertEqual(record["before"][0]["event_id"], record["after"][0]["event_id"])

    def test_compare_pagination_rejects_other_run_or_filter(self):
        base = self.capture(FUNCTIONAL / "F04_transporte_dato_alterado.log")
        new = self.capture(FUNCTIONAL / "N03_pass_transporte_match.log")
        first = self.compare(base, new, limit=1)
        page = first
        seen = []
        while True:
            self.assertEqual(len(page["records"]), 1)
            seen.extend(page["records"])
            if page["next_cursor"] is None:
                break
            self.assertLess(len(seen), first["total_matches"])
            page = self.compare(base, new, limit=1, cursor=page["next_cursor"])
        self.assertEqual(seen, self.compare(base, new, limit=100)["records"])
        self.assertEqual(len(seen), first["total_matches"])
        cursor = first["next_cursor"]
        self.assertIsNotNone(cursor)
        for left, right, filters in ((new, base, None), (base, new, {"severity": "UVM_INFO"})):
            with self.subTest(left=left, filters=filters):
                invalid = compare_runs(left, right, filters, storage=self.storage, limit=1, cursor=cursor)
                self.assertEqual(invalid["status"], "invalid_input")
        for limit in (0, 101, True):
            self.assertEqual(compare_runs(base, new, storage=self.storage, limit=limit)["status"], "invalid_input")
        self.assertEqual(first["base"]["correlation"]["status"], "DIVERGENCE")
        self.assertEqual(first["new"]["correlation"]["status"], "MATCH")

    def test_partial_input_and_different_tests_and_seeds_remain_visible(self):
        base = self.fixture("+UVM_TESTNAME=test_one -sv_seed 41\n"
                            "UVM_WARNING @ 1 ns: top [W] sample ignored\nTEST PASSED\n$finish\n")
        new = self.fixture("+UVM_TESTNAME=test_two -sv_seed 42\n"
                           "UVM_WARNING @ 1 ns: top [W] sample ignored\nTEST PASSED\n",
                           known_truncated=True)
        response = compare_runs(base, new, storage=self.storage)
        self.assertEqual(response["status"], "partial")
        self.assertIn("test_name_changed", {warning["code"] for warning in response["warnings"]})
        self.assertIn("seed_changed", {warning["code"] for warning in response["warnings"]})
        self.assertIn("partial_capture", {warning["code"] for warning in response["warnings"]})
        before, after = response["data"]["base"], response["data"]["new"]
        self.assertEqual((before["test_name"], str(before["seed"])), ("test_one", "41"))
        self.assertEqual((after["test_name"], str(after["seed"])), ("test_two", "42"))
        self.assertEqual(before["functional_result"]["result"], "PASS")
        self.assertEqual(after["functional_result"]["result"], "INDETERMINADO")

    def test_axi4_counts_and_functional_results_remain_traceable(self):
        failed = self.capture(AXI4 / "R02_axi4_fail.log")
        passed = self.capture(AXI4 / "R01_axi4_pass.log")
        data = self.compare(failed, passed)
        self.assertEqual(data["base"]["functional_result"]["result"], "FAIL")
        self.assertEqual(data["new"]["functional_result"]["result"], "PASS")
        self.assertEqual(data["base"]["counts"]["by_severity"]["UVM_ERROR"], 5)
        self.assertEqual(data["new"]["counts"]["by_severity"]["UVM_ERROR"], 0)
        for side in ("base", "new"):
            self.assertEqual(data[side]["test_name"], "burst_read_test")
            self.assertEqual(data[side]["correlation"]["status"], "NOT_OBSERVABLE")
        filtered = self.compare(failed, passed, {"severity": "UVM_ERROR"})
        cited = {ref["log_line_start"] for rec in filtered["records"] for ref in rec["before"]
                 if ref["severity"] == "UVM_ERROR"}
        self.assertEqual(cited, {147, 148, 149, 150, 169})

    def test_missing_and_illegible_capture_and_parameter_errors(self):
        run = self.capture(FUNCTIONAL / "N02_pass_con_warning.log")
        missing = "R-" + "0" * 32
        event = self.event(run, severity="UVM_WARNING")
        for base, new, status in ((run, missing, "not_found"), (missing, run, "not_found"),
                                  ("../other", run, "invalid_input"), (run, "../other", "invalid_input")):
            with self.subTest(base=base, new=new):
                error = compare_runs(base, new, storage=self.storage)
                self.assertEqual(error["status"], status)
                self.assertIsNone(error["data"])
        for event_id, question, status in (("bad", "¿Qué falta?", "invalid_input"),
                                            (f"E:{missing}:F0001:2", "¿Qué falta?", "invalid_input"),
                                            (f"E:{run}:F0001:9000", "¿Qué falta?", "not_found"),
                                            (event["event_id"], "   ", "invalid_input")):
            with self.subTest(event_id=event_id, question=question):
                error = suggest_instrumentation(run, event_id, question, storage=self.storage)
                self.assertEqual(error["status"], status)
                self.assertIsNone(error["data"])
        damaged = self.capture(FUNCTIONAL / "N03_pass_transporte_match.log")
        (self.storage / damaged / "F0001.jsonl").write_bytes(b"invalid\n")
        response = compare_runs(damaged, run, storage=self.storage)
        self.assertEqual(response["status"], "partial")
        self.assertIsNone(response["data"])

    def test_suggestions_distinguish_warnings_signals_and_assertions(self):
        run = self.fixture("UVM_WARNING monitor.sv(35) @ 2 ns: env.mon [WAIT] signal_path=tb.dut.ready\n")
        event = self.event(run, severity="UVM_WARNING")
        marker = self.work / "side_effect.txt"
        question = f"¿Cómo registrar la señal de este aviso? ; echo sample > {marker}"
        suggestions = self.suggest(run, event, question)
        self.assertFalse(marker.exists())
        self.assertIn("warning_context", suggestions)
        self.assertIn("signal_path", suggestions)
        self.assertIn("tb.dut.ready", json.dumps(suggestions["signal_path"]))
        self.assertNotIn("side_effect.txt", json.dumps(suggestions))
        assertion_run = self.capture(FUNCTIONAL / "F03_assertion_fallida.log")
        assertion = self.event(assertion_run, severity="UVM_ERROR")
        suggestions = self.suggest(assertion_run, assertion, "¿Qué capturar al fallar la assertion?")
        self.assertIn("assertion_context", suggestions)
        self.assertIn(assertion["event_id"], [ref["event_id"] for ref in suggestions["assertion_context"]["evidence"]])

    def test_suggestions_use_transport_evidence_and_unobserved_signal_is_not_invented(self):
        missing = self.capture(FUNCTIONAL / "F01_error_scoreboard.log")
        event = search_events(missing, {"severity": "UVM_ERROR"}, limit=1, storage=self.storage)["data"]["events"][0]
        suggestions = self.suggest(missing, event, "¿Cómo comprobar la entrega desde el monitor al scoreboard?")
        self.assertIn("monitor_publish", suggestions)
        self.assertIn("scoreboard_receive", suggestions)
        signal = self.suggest(missing, event, "¿Cómo observar la señal tb.inventada.ready?")
        self.assertIn("signal_path", signal)
        self.assertNotIn("tb.inventada.ready", json.dumps(signal))
        self.assertNotEqual(set(suggestions), set(signal))

        mismatch = self.capture(FUNCTIONAL / "F04_transporte_dato_alterado.log")
        error = self.event(mismatch, message_id="TRANSPORT_MISMATCH")
        transport = self.suggest(mismatch, error, "¿Cómo comparar los datos del monitor y el scoreboard?")
        self.assertIn("transaction_payload", transport)
        evidence = transport["transaction_payload"]["evidence"]
        self.assertTrue({5, 6}.issubset({ref["log_line_start"] for ref in evidence}), evidence)

    def test_suggestions_explain_missing_simulation_and_transport_closure(self):
        run = self.fixture("UVM_INFO @ 1 ns: env.mon [MON_PUBLISH] channel=req tid=2 data=0x11\n"
                           "UVM_INFO @ 2 ns: env.sb [SCB_RECEIVE] channel=req tid=2 data=0x11\n"
                           "TEST PASSED\n")
        published = self.event(run, message_id="MON_PUBLISH")
        suggestions = self.suggest(run, published, "¿Qué evidencia de cierre del transporte falta?")
        self.assertIn("transport_closure", suggestions)
        success = self.event(run, type="test_pass")
        suggestions = self.suggest(run, success, "¿Qué evidencia de cierre de la simulación falta?")
        self.assertIn("simulation_closure", suggestions)

    def test_question_selects_the_requested_signal_when_an_event_reports_two(self):
        run = self.fixture("UVM_ERROR @ 1 ns: top.check [HANDSHAKE] "
                           "signal=tb.dut.valid signal_path=tb.dut.ready\n")
        event = self.event(run, message_id="HANDSHAKE")
        suggestions = self.suggest(run, event, "¿Qué registrar para la señal tb.dut.ready?")
        item = suggestions["signal_path"]
        self.assertIn("tb.dut.ready", item["recommendation"] + item["instrumentation_point"])

    def test_compare_and_suggest_cli_json_and_human_references(self):
        base = self.capture(FUNCTIONAL / "F04_transporte_dato_alterado.log")
        new = self.capture(FUNCTIONAL / "N03_pass_transporte_match.log")
        event = self.event(base, message_id="TRANSPORT_MISMATCH")
        question = "¿Cómo observar los datos recibidos?"
        for operation, args, identifiers, expected in (
                ("compare", [base, new, "--limit", "1"], [base, new],
                 compare_runs(base, new, storage=self.storage, limit=1)),
                ("suggest", [base, event["event_id"], "--question", question], [base, event["event_id"]],
                 suggest_instrumentation(base, event["event_id"], question, storage=self.storage))):
            command = [sys.executable, "-B", "-m", "semana_4.logs", operation, *args, "--storage", str(self.storage)]
            with self.subTest(operation=operation):
                machine = subprocess.run([*command, "--json"], cwd=ROOT, capture_output=True, timeout=30)
                self.assertEqual((machine.returncode, machine.stderr), (0, b""))
                self.assertEqual(json.loads(machine.stdout), expected)
                human = subprocess.run(command, cwd=ROOT, capture_output=True, timeout=30)
                self.assertEqual((human.returncode, human.stderr), (0, b""))
                text = human.stdout.decode("utf-8")
                self.assertFalse(text.lstrip().startswith("{"))
                for identity in identifiers:
                    self.assertIn(identity, text)


class VivadoCopyTests(unittest.TestCase):
    def setUp(self):
        self.entries = json.loads((REAL / "manifest_vivado.json").read_bytes())["files"]

    def test_sixty_unique_readable_copies_and_diversity(self):
        self.assertEqual(Counter(item["dataset"] for item in self.entries), {name: 30 for name in SOURCES})
        self.assertEqual(len({item["sha256"] for item in self.entries}), 60)
        self.assertEqual(len({item["local_path"] for item in self.entries}), 60)
        self.assertEqual({item["status"] for item in self.entries}, {"PASS", "UVM_ERROR", "TIMEOUT", "NO_SUMMARY"})
        self.assertEqual({item["verbosity"] for item in self.entries if item["verbosity"]},
                         {"UVM_LOW", "UVM_MEDIUM", "UVM_HIGH", "UVM_FULL", "UVM_DEBUG"})
        for item in self.entries:
            with self.subTest(path=item["local_path"]), TemporaryDirectory(dir=HERE) as storage:
                source = REAL / item["local_path"]
                self.assertTrue(source.resolve().is_relative_to((REAL / SOURCES[item["dataset"]]).resolve()))
                self.assertEqual(Path(item["source_path"]).name, "xsim.log")
                self.assertFalse(item["known_truncated"])
                self.assertEqual(source.stat().st_size, item["bytes"])
                raw = source.read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), item["sha256"])
                result = ingest_log(source, allowed_root=REAL, storage=storage)
                self.assertIn(result["status"], {"ok", "partial"}, result["warnings"])
                try:
                    raw.decode("utf-8")
                except UnicodeDecodeError:
                    self.assertEqual(result["status"], "partial")
                    self.assertIn("decode_replacement", {warning["code"] for warning in result["warnings"]})
                prov, = result["provenance"]
                self.assertEqual(prov["sha256"], item["sha256"])
                self.assertGreater(prov["line_count"], 0)
                counts = count_events(result["run_id"], storage=storage)
                self.assertIsNotNone(counts["data"], counts["warnings"])
                self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), item["sha256"])

    def test_copies_match_both_external_indexes_and_original_bytes(self):
        base = Path(os.environ.get("RCA_DATOS_EXTERNOS", ROOT.parent / "Archivos-adicionales-residencia")).resolve()
        if os.name == "nt" and not str(base).startswith("\\\\?\\"):
            base = Path("\\\\?\\" + str(base))
        for dataset in SOURCES:
            root = base / dataset
            index = root / "indice_logs.json"
            if not index.is_file():
                self.skipTest(f"Falta índice de Vivado {index}")
            metadata = json.loads(index.read_bytes())
            indexed = {(case["test"], log["path"]): (case, log)
                       for case in metadata["cases"] for log in case["logs"]}
            for item in self.entries:
                if item["dataset"] != dataset:
                    continue
                with self.subTest(source=item["source_path"]):
                    case, log = indexed[item["test"], item["source_path"]]
                    for key in ("bytes", "sha256", "known_truncated"):
                        self.assertEqual(item[key], log[key])
                    for key in ("status", "verbosity", "uvm_testname"):
                        self.assertEqual(item[key], case.get(key))
                    self.assertEqual(item["base"], case.get("base", case["test"]))
                    original = root / item["source_path"]
                    self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(), item["sha256"])


if __name__ == "__main__":
    unittest.main()
