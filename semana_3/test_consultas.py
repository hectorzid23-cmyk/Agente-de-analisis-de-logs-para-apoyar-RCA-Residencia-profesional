"""Pruebas del contrato factual, de las fichas anotadas y de la política funcional."""
import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from semana_2.ingestion import ingest_log
from semana_3.consultas import RunIndex, count_events, search_events

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


class QueryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(dir=HERE)
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.storage = self.work / "capturas"

    def capture(self, path, root=ROOT, **metadata):
        capture = ingest_log(path, allowed_root=root, storage=self.storage, metadata=metadata)
        self.assertNotEqual(capture["status"], "invalid_input")
        return RunIndex(capture["run_id"], storage=self.storage)

    def fixture(self, text, name="control.log", **metadata):
        source = self.work / name
        source.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
        return self.capture(source, self.work, **metadata)

    def result(self, index, value, reason):
        decision = index.count_events()["data"]["functional_result"]
        self.assertEqual((decision["result"], decision["reason_code"]), (value, reason))
        return decision

    def get_events(self, index, filters=None):
        events, cursor = [], None
        while True:
            response = index.search_events(filters, limit=7, cursor=cursor)
            self.assertIn(response["status"], ("ok", "partial"))
            page = response["data"]
            events.extend(page["events"])
            cursor = page["next_cursor"]
            if cursor is None:
                self.assertEqual(len(events), page["total_matches"])
                self.assertEqual(len({event["event_id"] for event in events}), len(events))
                return events

    def test_five_annotated_runs_and_24_fragments(self):
        total = 0
        for path in sorted((ROOT / "semana_1/etiquetas").glob("C*.json")):
            with self.subTest(case=path.name):
                annotation = load(path)
                source = (path.parent / annotation["fuente"]["log_file"]).resolve()
                index = self.capture(source)
                counted = index.count_events()["data"]
                self.assertEqual(counted["functional_result"]["result"], annotation["resultado"]["funcional"])
                self.assertEqual(index.provenance[0]["sha256"], annotation["fuente"]["sha256_local"])
                by_line = {event["log_line_start"]: event for event in self.get_events(index)}
                for sample in annotation["eventos"]:
                    event = by_line[sample["log_line_start"]]
                    self.assertEqual(event["log_line_end"], sample["log_line_end"])
                    self.assertEqual(event["fragment"], sample["texto_original"][:500])
                    if sample["dominio_severidad"] == "UVM":
                        self.assertEqual(event["severity"], sample["severidad_original"])
                        self.assertEqual(event["message_id"], sample["message_id"])
                    total += 1
        self.assertEqual(total, 24)

    def test_ten_functional_cases_counts_outcomes_and_search(self):
        root = ROOT / "pruebas_funcionales_logs"
        cases = load(root / "manifest.json")["casos"]
        self.assertEqual(len(cases), 10)
        for case in cases:
            with self.subTest(case=case["case_id"]):
                source = root / case["archivo"]
                index = self.capture(source, root, encoding=case.get("codificacion"))
                data = count_events(index.run_id, storage=self.storage)["data"]
                self.assertEqual(data["functional_result"]["result"], case["esperado"]["resultado_funcional"])
                expected = case["esperado"].get("conteos_eventos_uvm")
                if expected:
                    self.assertEqual(data["by_severity"], {"UVM_" + tag: n for tag, n in expected.items()})
                self.assertEqual(index.provenance[0]["sha256"], case["sha256"])
                by_line = {event["log_line_start"]: event for event in self.get_events(index)}
                for group in case.get("evidencia", []):
                    for sample in group["apariciones"]:
                        event = by_line[sample["linea"]]
                        self.assertTrue(event["fragment"].startswith(sample["texto"][:500]))
                self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), case["sha256"])
                if case["case_id"].startswith("N02"):
                    clue, = self.get_events(index, {"type": "warning"})
                    self.assertEqual(clue["diagnostic_clues"], ["UVM_WARNING"])
                if case["case_id"].startswith(("N03", "F04")):
                    monitor = self.get_events(index, {"type": "monitor_publish"})
                    receiver = self.get_events(index, {"type": "scoreboard_receive"})
                    self.assertEqual(len(monitor), len(receiver))
                    self.assertEqual(monitor[0]["transaction"]["transaction_id"], "17")
                    self.assertEqual(monitor[0]["transaction"]["fields"]["data"], "0x2a")
                    self.assertEqual(receiver[0]["transaction"]["fields"]["data"],
                                     "0x2b" if case["case_id"].startswith("F04") else "0x2a")
                if case["case_id"].startswith("F03"):
                    native, uvm = self.get_events(index, {"type": "assertion"})
                    self.assertIsNone(native["severity"])
                    self.assertEqual((native["source_file"], native["source_line"]), ("fixture_assertions.sv", 25))
                    self.assertEqual(uvm["severity"], "UVM_ERROR")

    def test_43_robustness_cases_and_encoding_equivalence(self):
        root = ROOT / "pruebas_robustez_logs"
        cases = load(root / "manifest.json")["casos"]
        self.assertEqual(len(cases), 43)
        groups = {}
        for case in cases:
            with self.subTest(case=case["archivo"]):
                truncated = case["prefijo_truncado"]
                index = self.capture(case["archivo"], root, encoding=case["codificacion_conocida"],
                                     known_truncated=truncated)
                counted = index.count_events()
                data = counted["data"]
                self.assertIsNotNone(data)
                if truncated or counted["status"] == "partial":
                    self.assertNotEqual(data["functional_result"]["result"], "PASS")
                if case["error_decodificacion_estricta"]:
                    self.assertEqual(data["total_matches"], 0)
                group = case["grupo_texto_equivalente"]
                if group:
                    signature = data["by_severity"], data["by_type"], data["functional_result"]["result"]
                    self.assertEqual(signature, groups.setdefault(group, signature))
                self.assertEqual(hashlib.sha256((root / case["archivo"]).read_bytes()).hexdigest(),
                                 case["sha256"])

    def test_fpu_real_transaction_channels(self):
        index = self.capture("pruebas_archivos_reales_logs/fpu_random_test_seed1.log.txt")
        self.assertEqual(index.status, "partial")
        self.result(index, "INDETERMINADO", "incomplete_capture")
        for kind in ("monitor_publish", "scoreboard_receive"):
            events = self.get_events(index, {"type": kind})
            self.assertEqual(len(events), 40)
            for channel in ("req", "rsp"):
                self.assertEqual(sum(event["transaction"]["channel"] == channel for event in events), 20)
            self.assertTrue(all("tid" in event["transaction"]["fields"] and event["seed"] == "1" for event in events))
        sample = self.get_events(index, {"message_id": "FPU_MONITOR_REQ", "time_from": 75000,
                                         "time_to": 75000, "time_unit": "raw"})
        self.assertEqual(sample[0]["transaction"]["fields"]["op"], "FMUL")
        self.assertEqual(sample[0]["transaction"]["transaction_id"], "2(x)")
        self.assertIsNone(sample[0]["time"]["unit"])

    def test_vivado_monitor_and_scoreboard_emitter(self):
        index = self.fixture(
            "UVM_INFO axis_read_monitor.sv(73) @ 10000: uvm_test_top.env.axis_r_agt.monitor [] MM2S READ Monitor\n"
            "UVM_INFO apb_monitor.sv(20) @ 20000: uvm_test_top.env.monitor [MON_READ] Collected Read | Addr: 0x64f0 | Data: 0x0\n"
            "UVM_INFO ram_scoreboard.sv(67) @ 30000: uvm_test_top.env_h.scoreboard_h [write_mon OUT ] item\n")
        monitors = self.get_events(index, {"type": "monitor_message"})
        self.assertEqual(len(monitors), 2)
        event, = self.get_events(index, {"message_id": ""})
        self.assertEqual(event["source_line"], 73)
        self.assertEqual(event["time"]["value"], "10000")
        self.assertEqual(event["component"], "uvm_test_top.env.axis_r_agt.monitor")
        self.assertEqual(monitors[1]["observed_fields"], {"addr": "0x64f0", "data": "0x0"})
        self.assertEqual(self.get_events(index, {"type": "monitor_publish"}), [])
        board, = self.get_events(index, {"type": "scoreboard_message"})
        self.assertEqual(board["message_id"], "write_mon OUT")

    def test_truncation_conflict_and_failure_precedence(self):
        passed = "UVM_INFO @ 0: top [RESULT] TEST PASSED\n"
        failed = "UVM_INFO @ 1: top [RESULT] TEST FAILED\n"
        finish = "$finish\n"
        fatal = "UVM_FATAL @ 2: top [FATAL] abort\n"
        self.result(self.fixture(passed), "INDETERMINADO", "missing_finish_after_success")
        self.result(self.fixture(finish + passed), "INDETERMINADO", "missing_finish_after_success")
        self.result(self.fixture(passed + finish, known_truncated=True), "INDETERMINADO", "incomplete_capture")
        self.result(self.fixture(passed + failed + finish), "INDETERMINADO", "conflicting_test_markers")
        self.result(self.fixture(failed), "FAIL", "explicit_test_failure")
        self.result(self.fixture(passed + failed + fatal + finish, known_truncated=True),
                    "FAIL", "explicit_uvm_or_scoreboard_failure")
        self.result(self.fixture(passed.encode() + b"UVM_FATAL @ 3: top [BAD] \xff\n" + finish.encode()),
                    "INDETERMINADO", "incomplete_capture")
        self.result(self.fixture(passed + finish.rstrip()), "PASS", "success_then_finish")

    def test_external_assertions_and_watchdog(self):
        begin = "UVM_INFO @ 0: top [RESULT] TEST PASSED\n"
        watchdog = "UVM_WARNING @ 1: top [UVM_WATCHDOG] timeout approaching\n"
        assertions = "Error: Assertion violation timeout\nASSERT_FAIL req_ack\nErrors: 2\n"
        index = self.fixture(begin + watchdog + "$finish\n")
        event, = self.get_events(index, {"type": "watchdog"})
        self.assertEqual(event["diagnostic_clues"], ["UVM_WARNING", "UVM_WATCHDOG"])
        self.result(index, "PASS", "success_then_finish")
        index = self.fixture(begin + assertions + "$finish\n")
        self.assertEqual(len(self.get_events(index, {"type": "assertion"})), 2)
        self.result(index, "INDETERMINADO", "assertion_requires_review")
        self.result(self.fixture(begin + assertions + "ERROR: $cast failed\n$finish\n"),
                    "FAIL", "explicit_tool_error")
        self.result(self.fixture("UVM_FATAL @ 0: top [UVM_WATCHDOG] stalled\n"),
                    "FAIL", "explicit_uvm_or_scoreboard_failure")

    def test_explicit_scoreboard_failure_and_warning(self):
        message = " @ 4: top.scoreboard [SCB] MISMATCH addr=0x12 expected=2 observed=3\n"
        index = self.fixture("UVM_INFO" + message)
        compare, = self.get_events(index, {"type": "scoreboard_mismatch"})
        self.assertEqual(compare["observed_fields"]["observed"], "3")
        self.result(index, "FAIL", "explicit_uvm_or_scoreboard_failure")
        self.result(self.fixture("UVM_WARNING" + message + "TEST PASSED\n$finish\n"),
                    "PASS", "success_then_finish")

    def test_aggregate_totals_are_not_individual_events(self):
        header = "--- UVM Report Summary ---\n** Report counts by severity\n"
        counts = "UVM_INFO : 1\nUVM_WARNING : 4\nUVM_ERROR : 2\nUVM_FATAL : 0\n"
        index = self.fixture("UVM_INFO @ 0: top [RNTST] Running test counter...\n" + header + counts)
        data = index.count_events()["data"]
        self.assertEqual(data["total_matches"], 1)
        self.assertEqual(data["by_severity"]["UVM_ERROR"], 0)
        summary, = data["uvm_summary"]["reports"]
        self.assertEqual(summary["delta_declared_minus_observed"]["UVM_WARNING"], 4)
        self.assertEqual(summary["status"], "discrepancy")
        evidence = self.result(index, "FAIL", "positive_uvm_summary")["evidence"]
        self.assertEqual(evidence[0]["log_line_start"], 6)
        index = self.fixture("TEST PASSED\n" + header + counts + "UVM_ERROR : 0\n$finish\n")
        self.result(index, "INDETERMINADO", "ambiguous_uvm_summary")
        self.assertEqual(index.count_events()["data"]["uvm_summary"]["reports"][0]["repeated"], ["UVM_ERROR"])
        index = self.fixture("TEST PASSED\nUVM_ERROR : 9\n$finish\n")
        self.result(index, "INDETERMINADO", "unscoped_uvm_error_total")

    def test_filters_time_and_cursor(self):
        index = self.fixture(
            "+UVM_TESTNAME=sample -sv_seed 103\n"
            "UVM_WARNING tb.sv(7) @ 12 ps: top [W] Warmup 23\n"
            "UVM_WARNING tb.sv(8) @ 0.012 ns: top [W] Warmup 45\n"
            "UVM_WARNING tb.sv(9) @ 12: top [W] Warmup 67\n")
        filters = dict(test_name="sample", severity="UVM_WARNING", text="WARMUP", regex=r"^Warmup \d+$",
                       time_from="12", time_to=12, time_unit="ps", file_id="F0001")
        data = index.count_events(filters)["data"]
        self.assertEqual(data["total_matches"], 2)
        self.assertEqual(data["by_test"], [{"test_name": "sample", "count": 2}])
        page = index.search_events(filters, 1)["data"]
        self.assertEqual(page["events"][0]["seed"], "103")
        self.assertEqual(page["events"][0]["source_line"], 7)
        next_page = search_events(index.run_id, filters, 1, page["next_cursor"], storage=self.storage)["data"]
        self.assertEqual(next_page["events"][0]["source_line"], 8)
        self.assertIsNone(next_page["next_cursor"])
        self.assertEqual(index.search_events({}, cursor=page["next_cursor"])["status"], "invalid_input")
        self.assertEqual(index.count_events({"time_from": 12, "time_unit": "raw"})["data"]["total_matches"], 1)
        for invalid in ({"regex": "(a+)+"}, {"time_from": True, "time_unit": "ps"},
                        {"time_from": 2, "time_to": 1, "time_unit": "ps"}, {"time_from": 1}, {"unknown": "x"}):
            self.assertEqual(index.count_events(invalid)["status"], "invalid_input")
        self.assertEqual(index.search_events(limit=101)["status"], "invalid_input")

    def test_old_and_damaged_captures(self):
        index = self.fixture("TEST PASSED\n$finish\n")
        manifest = self.storage / index.run_id / "manifest.json"
        original = load(manifest)
        original["schema_version"] = "1.0"
        original["data"] = {}
        manifest.write_text(json.dumps(original), encoding="utf-8")
        self.result(RunIndex(index.run_id, storage=self.storage), "PASS", "success_then_finish")
        records = manifest.parent / original["provenance"][0]["records"]
        records.write_text("", encoding="utf-8")
        bad = count_events(index.run_id, storage=self.storage)
        self.assertEqual(bad["status"], "partial")
        self.assertIsNone(bad["data"])
        self.assertEqual(count_events("../other", storage=self.storage)["status"], "invalid_input")
        self.assertEqual(count_events("R-" + "0" * 32, storage=self.storage)["status"], "not_found")

    def test_file_boundaries_preserve_provenance(self):
        self.fixture("UVM_INFO @ 0: top [RESULT] TEST PASSED\n", name="a.log")
        self.fixture("$finish\n", name="b.log")
        index = self.capture(["a.log", "b.log"], self.work)
        self.result(index, "INDETERMINADO", "multiple_files_scope_unconfirmed")
        self.assertEqual([event["file_id"] for event in self.get_events(index)], ["F0001", "F0002"])
        self.assertEqual(index.count_events({"file_id": "F0002"})["data"]["total_matches"], 1)


if __name__ == "__main__":
    unittest.main()
