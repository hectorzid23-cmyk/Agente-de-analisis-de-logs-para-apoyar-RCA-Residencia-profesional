"""Pruebas de aceptación de las consultas y comandos de la semana 4."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from semana_2.ingestion import ingest_log
from semana_3.consultas import count_events, search_events
from semana_4.consultas import RunIndex, get_event_context, get_log_summary, get_signal_refs


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HISTORICAL = "R-a759654fd4c541049bfac1e6f354fda5"
FUNCTIONAL = "pruebas_funcionales_logs/casos/"
VIVADO_CASES = {
    "uvm_projects_vivado": "AbhishekTaur__YAPP-UVM-Verification__testMaster_test",
    "uvm_projects_vivado_variants": "AbhishekTaur__YAPP-UVM-Verificatio__testMaster_test",
}


class Week4Tests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=HERE)
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.storage = self.work / "captures"

    def capture(self, paths, root=ROOT, **metadata):
        result = ingest_log(paths, allowed_root=root, storage=self.storage, metadata=metadata)
        self.assertIn(result["status"], ("ok", "partial"), result)
        return result["run_id"]

    def fixture(self, filename, content):
        path = self.work / filename
        path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
        return path

    def search(self, run, **filters):
        return search_events(run, filters, storage=self.storage)["data"]["events"]

    def test_summary_explains_functional_status_and_scopes_counts(self):
        run = self.capture(FUNCTIONAL + "N02_pass_con_warning.log")
        index = RunIndex(run, storage=self.storage)
        summary = index.get_log_summary({"severity": "UVM_WARNING"})
        self.assertEqual(summary, get_log_summary(run, {"severity": "UVM_WARNING"}, storage=self.storage))
        self.assertEqual(summary["status"], "ok")
        self.assertEqual(summary["test_name"], "N02_pass_con_warning")
        data = summary["data"]
        decision = data["functional_result"]
        self.assertEqual((decision["result"], decision["reason_code"]), ("PASS", "success_then_finish"))
        self.assertTrue(decision["reason"].strip())
        self.assertEqual(data["counts"]["total_matches"], 1)
        self.assertEqual(data["counts"]["by_severity"]["UVM_WARNING"], 1)
        self.assertEqual(data["counts"]["by_severity"]["UVM_INFO"], 0)
        clue, = data["warning_clues"]["items"]
        event, = self.search(run, severity="UVM_WARNING")
        self.assertEqual(data["warning_clues"]["total"], 1)
        self.assertEqual(clue["event_id"], event["event_id"])
        self.assertEqual((clue["message_id"], clue["source_line"], clue["log_line_start"]), ("WARMUP", 12, 5))
        self.assertEqual(index.get_event_context(event["event_id"])["data"]["event"]["event_id"], event["event_id"])

        failed = self.capture(FUNCTIONAL + "F01_error_scoreboard.log", known_truncated=True)
        response = get_log_summary(failed, storage=self.storage)
        self.assertEqual(response["status"], "partial")
        decision = response["data"]["functional_result"]
        self.assertEqual((decision["result"], decision["reason_code"]),
                         ("FAIL", "explicit_uvm_or_scoreboard_failure"))
        errors = response["data"]["relevant_errors"]["items"]
        self.assertEqual([item["log_line_start"] for item in errors if item["severity"] == "UVM_ERROR"], [5, 6])
        self.assertEqual([item["log_line_start"] for item in decision["evidence"]], [5, 6])
        self.assertIn("known_truncated", {item["code"] for item in response["warnings"]})

        missing = self.capture(self.fixture("missing.log", "TEST PASSED\n"), self.work)
        decision = get_log_summary(missing, storage=self.storage)["data"]["functional_result"]
        self.assertEqual((decision["result"], decision["reason_code"]),
                         ("INDETERMINADO", "missing_finish_after_success"))
        self.assertIn("cierre", decision["reason"].casefold())

    def test_summary_observability_is_based_on_messages_from_both_sides(self):
        run = self.capture(FUNCTIONAL + "N03_pass_transporte_match.log")
        scope = {"type": "test_start"}
        correlation = get_log_summary(run, scope, storage=self.storage)["data"]["correlation"]
        self.assertEqual(correlation["status"], "NOT_EVALUATED")
        self.assertEqual(correlation["monitor_publish"]["total"], 2)
        self.assertEqual(correlation["scoreboard_receive"]["total"], 2)
        self.assertEqual([item["log_line_start"] for item in correlation["monitor_publish"]["evidence"]], [5, 7])

        path = self.fixture("one_side.log", "UVM_INFO @ 1: mon [MON_PUBLISH] tid=17\n")
        one_side = self.capture(path, self.work)
        correlation = get_log_summary(one_side, storage=self.storage)["data"]["correlation"]
        self.assertEqual(correlation["status"], "NOT_OBSERVABLE")
        self.assertEqual(correlation["monitor_publish"]["total"], 1)
        self.assertEqual(correlation["scoreboard_receive"]["total"], 0)
        self.assertTrue(correlation["reason"].strip())

    def test_summary_preserves_unitless_and_explicit_times(self):
        path = self.fixture("time.log", "UVM_INFO @ 8: top [ONE] raw\n"
                                 "UVM_INFO @ 2: top [TWO] raw\n"
                                 "UVM_INFO @ 1 ns: top [THREE] explicit\n"
                                 "UVM_INFO @ 500 ps: top [FOUR] explicit\n")
        run = self.capture(path, self.work)
        windows = get_log_summary(run, storage=self.storage)["data"]["time_windows"]
        self.assertEqual(windows["total"], 2)
        self.assertEqual(len(windows["items"]), 2)
        events = {event["log_line_start"]: event for event in self.search(run)}
        by_basis = {item["basis"]: item for item in windows["items"]}
        for basis, (first, last) in {"raw": (2, 1), "with_unit": (4, 3)}.items():
            with self.subTest(basis=basis):
                window = by_basis[basis]
                self.assertEqual(window["file_id"], "F0001")
                for key, line in (("first", first), ("last", last)):
                    self.assertEqual(window[key]["event_id"], events[line]["event_id"])
                    self.assertEqual(window[key]["time"], events[line]["time"])

    def test_warning_samples_prioritize_the_error_component_and_bound_long_fields(self):
        warnings = "".join(f"UVM_WARNING @ {n}: env.other [W{n}] routine warning\n" for n in range(12))
        oversized = "a" * 15000
        content = (warnings + "UVM_WARNING @ 12: env.monitor [NEAR] check before failure\n"
                   + f"UVM_ERROR @ 13: env.monitor [FAIL] data={oversized}\n")
        run = self.capture(self.fixture("many.log", content), self.work)
        data = get_log_summary(run, storage=self.storage)["data"]
        clues = data["warning_clues"]
        self.assertEqual(clues["total"], 13)
        self.assertEqual(len(clues["items"]), 10)
        self.assertEqual([item["message_id"] for item in clues["items"]],
                         ["NEAR", *[f"W{n}" for n in range(9)]])
        error, = data["relevant_errors"]["items"]
        self.assertNotIn(oversized, json.dumps(error))
        context = get_event_context(run, error["event_id"], before=32, after=0, storage=self.storage)["data"]
        self.assertEqual(len(context["neighboring_events"]), 10)
        self.assertNotIn(oversized, json.dumps(context))

    def test_context_matches_physical_lines_and_stays_within_file(self):
        source = self.fixture("first.log", "prólogo\r\n"
                              "# UVM_WARNING warning.sv(39) @ 1: top.monitor [WARN] atención\r\n"
                              "#   continuación signal=tb.dut.ready\r\n"
                              "終" + "z" * 3000 + "\r\n"
                              "# UVM_INFO @ 2: top [FOLLOW] vecino\r\n")
        other = self.fixture("second.log", "UVM_INFO @ 3: top [OTHER] otro archivo\n")
        run = self.capture([source, other], self.work)
        warning, = self.search(run, severity="UVM_WARNING")
        response = get_event_context(run, warning["event_id"], before=32, after=32, storage=self.storage)
        data = response["data"]
        self.assertEqual((data["event"]["log_line_start"], data["event"]["log_line_end"]), (2, 3))
        lines = data["lines"]
        self.assertEqual([line["log_line_start"] for line in lines], [1, 2, 3, 4, 5])
        originals = source.read_bytes().decode("utf-8").splitlines()
        for row, original in zip(lines, originals):
            self.assertEqual((row["file_id"], row["log_file"]), ("F0001", source.name))
            if row["text_truncated"]:
                self.assertLess(len(row["texto_original"]), len(original))
                self.assertTrue(original.startswith(row["texto_original"]))
            else:
                self.assertEqual(row["texto_original"], original)
        self.assertTrue(lines[3]["text_truncated"])
        self.assertEqual([event["message_id"] for event in data["neighboring_events"]], ["FOLLOW"])
        self.assertIn("tb.dut.ready", json.dumps(data["references"]["signal_refs"]))
        self.assertIn("warning.sv", json.dumps(data["references"]["source_locations"]))
        anchor_only = get_event_context(run, warning["event_id"], 0, 0, storage=self.storage)
        self.assertEqual([row["log_line_start"] for row in anchor_only["data"]["lines"]], [2, 3])

    def test_signal_occurrences_by_event_and_path_with_cursor(self):
        first = self.fixture("first.log", b"UVM_WARNING src.sv(7) @ 5 ns: top.monitor [W] signal=tb.dut.ready addr=0x10\n"
                             b"    signal_path: tb.dut.ready\n"
                             b"UVM_INFO @ 6: uvm_test_top.env [OTHER] addr=tb.dut.ready\n"
                             b"Instance: /tb/dut/ready\n"
                             b"signal=tb.dut.ready \xff\n")
        second = self.fixture("second.log", "signal=tb.dut.ready\n"
                              "UVM_INFO @ 7: top [CASE] signal=tb.dut.Ready\n")
        run = self.capture([first, second], self.work)
        warning, = self.search(run, severity="UVM_WARNING")
        by_event = get_signal_refs(run, event_id=warning["event_id"], storage=self.storage)
        self.assertEqual(by_event["status"], "partial")
        self.assertEqual(by_event["data"]["total_matches"], 2)
        item = by_event["data"]["occurrences"][0]
        self.assertEqual((item["source_file"], item["source_line"]), ("src.sv", 7))
        self.assertEqual((item["time"]["value"], item["time"]["unit"]), ("5", "ns"))

        page1 = get_signal_refs(run, signal_path="tb.dut.ready", limit=2, storage=self.storage)["data"]
        self.assertEqual(page1["total_matches"], 3)
        self.assertEqual([(r["file_id"], r["log_line_start"]) for r in page1["occurrences"]],
                         [("F0001", 1), ("F0001", 2)])
        self.assertIsInstance(page1["next_cursor"], str)
        page2 = get_signal_refs(run, signal_path="tb.dut.ready", limit=2, cursor=page1["next_cursor"],
                                storage=self.storage)["data"]
        standalone, = page2["occurrences"]
        self.assertEqual((standalone["file_id"], standalone["log_line_start"]), ("F0002", 1))
        self.assertIsNone(standalone["event_id"])
        self.assertIsNone(standalone.get("time"))
        self.assertIsNone(standalone.get("source_file"))
        self.assertIsNone(page2["next_cursor"])
        for path in ("/tb/dut/ready", "uvm_test_top.env", "tb.dut.READY"):
            with self.subTest(path=path):
                response = get_signal_refs(run, signal_path=path, storage=self.storage)
                self.assertEqual(response["data"]["status"], "no_observado")
                self.assertEqual(response["data"]["occurrences"], [])
        wrong = get_signal_refs(run, signal_path="tb.dut.Ready", cursor=page1["next_cursor"], storage=self.storage)
        self.assertEqual(wrong["status"], "invalid_input")

    def test_context_marks_lossy_lines_and_validates_arguments(self):
        path = self.fixture("bytes.log", b"UVM_WARNING @ 5: top [W] aviso\n"
                            b"signal=tb.dut.ready \xff\n")
        run = self.capture(path, self.work)
        event, = self.search(run, severity="UVM_WARNING")
        event_id = event["event_id"]
        response = get_event_context(run, event_id, storage=self.storage)
        self.assertEqual(response["status"], "partial")
        self.assertTrue(response["data"]["lines"][1]["decoding_lossy"])
        self.assertIn("\ufffd", response["data"]["lines"][1]["texto_original"])
        self.assertEqual(response["data"]["references"]["signal_refs"], [])
        for before, after in ((-1, 0), (True, 0), (0, 33), (0.5, 0)):
            with self.subTest(before=before, after=after):
                actual = get_event_context(run, event_id, before, after, storage=self.storage)
                self.assertEqual(actual["status"], "invalid_input")
        other = self.capture(path, self.work)
        for invalid in ("bad", event_id.replace(run, other)):
            self.assertEqual(get_event_context(run, invalid, storage=self.storage)["status"], "invalid_input")
        absent = f"E:{run}:F0001:999"
        self.assertEqual(get_event_context(run, absent, storage=self.storage)["status"], "not_found")
        self.assertEqual(get_signal_refs(run, event_id=absent, storage=self.storage)["status"], "not_found")
        self.assertEqual(get_signal_refs(run, storage=self.storage)["status"], "invalid_input")
        self.assertEqual(get_signal_refs(run, event_id=event_id, signal_path="tb.dut.ready",
                                         storage=self.storage)["status"], "invalid_input")

    def test_historical_missing_and_damaged_captures(self):
        historical = ROOT / "semana_2/ejemplos/capturas"
        old = RunIndex(HISTORICAL, storage=historical)
        self.assertEqual(old.get_log_summary()["data"]["functional_result"]["result"], "PASS")
        event = old.search_events(limit=1)["data"]["events"][0]
        self.assertEqual(old.get_event_context(event["event_id"])["status"], "ok")
        run = self.capture(self.fixture("bad.log", "TEST PASSED\n$finish\n"), self.work)
        manifest = self.storage / run / "manifest.json"
        records = json.loads(manifest.read_bytes())["provenance"][0]["records"]
        (manifest.parent / records).write_bytes(b"not JSONL\n")
        for run_id, status in ((run, "partial"), ("R-" + "0" * 32, "not_found")):
            with self.subTest(status=status):
                responses = [get_log_summary(run_id, storage=self.storage),
                             get_event_context(run_id, f"E:{run_id}:F0001:1", storage=self.storage),
                             get_signal_refs(run_id, signal_path="tb.ready", storage=self.storage)]
                for response in responses:
                    self.assertEqual(response["status"], status)
                    self.assertIsNone(response["data"])
                    self.assertTrue(response["warnings"])

    def cli(self, command, *arguments, expected_exit=0, as_json=True):
        options = ["--json"] if as_json else []
        process = subprocess.run(
            [sys.executable, "-B", "-m", "semana_4.logs", command,
             "--storage", str(self.storage), *arguments, *options],
            cwd=ROOT, capture_output=True, timeout=30,
        )
        self.assertEqual(process.returncode, expected_exit, (process.stdout, process.stderr))
        self.assertEqual(process.stderr, b"")
        return json.loads(process.stdout) if as_json else process.stdout.decode("utf-8")

    def test_six_cli_commands_and_utf8_json_match_public_api(self):
        path = self.fixture("cli.log", "+UVM_TESTNAME=cli\n"
                            "UVM_ERROR @ 1 ns: top [ERR] revisión de señal signal=tb.dut.ready\n")
        ingest = self.cli("ingest", str(path), "--allowed-root", str(self.work))
        run = ingest["run_id"]
        self.assertEqual(ingest, json.loads((self.storage / run / "manifest.json").read_bytes()))
        select = {"severity": "UVM_ERROR"}
        search = search_events(run, select, limit=1, storage=self.storage)
        event, = search["data"]["events"]
        event_id = event["event_id"]
        scope = ("--severity", "UVM_ERROR")
        commands = [
            ("summary", (run, *scope), get_log_summary(run, select, storage=self.storage)),
            ("count", (run, *scope), count_events(run, select, storage=self.storage)),
            ("search", (run, *scope, "--limit", "1"), search),
            ("context", (run, event_id), get_event_context(run, event_id, storage=self.storage)),
            ("signals", (run, "--signal-path", "tb.dut.ready"),
             get_signal_refs(run, signal_path="tb.dut.ready", storage=self.storage)),
            ("signals", (run, "--event-id", event_id),
             get_signal_refs(run, event_id=event_id, storage=self.storage)),
        ]
        for command, arguments, expected in commands:
            with self.subTest(command=command, arguments=arguments[1:]):
                self.assertEqual(self.cli(command, *arguments), expected)
                human = self.cli(command, *arguments, as_json=False)
                self.assertIn("cli", human)
                self.assertFalse(human.lstrip().startswith("{"))
        self.assertIn("revisión de señal", event["message"])
        self.assertTrue(self.cli("ingest", str(path), "--allowed-root", str(self.work), as_json=False).strip())
        missing = "R-" + "0" * 32
        self.assertEqual(self.cli("summary", missing, expected_exit=1)["status"], "not_found")
        invalid = self.cli("context", run, event_id, "--before", "33", expected_exit=2)
        self.assertEqual(invalid["status"], "invalid_input")

    def test_indexed_vivado_samples_are_read_only_and_traceable(self):
        directory = Path(os.environ.get("RCA_DATOS_EXTERNOS") or ROOT.parent / "Archivos-adicionales-residencia").resolve()
        if os.name == "nt" and not str(directory).startswith("\\\\?\\"):
            directory = Path("\\\\?\\" + str(directory))
        for dataset, case_name in VIVADO_CASES.items():
            with self.subTest(dataset=dataset):
                root = directory / dataset
                index = root / "indice_logs.json"
                if not index.is_file():
                    self.skipTest(f"Índice Vivado no disponible: {index}")
                case = next(case for case in json.loads(index.read_bytes())["cases"] if case["test"] == case_name)
                sample = next(item for item in case["logs"] if item["path"].endswith("/xsim.log"))
                path = root / sample["path"]
                raw = path.read_bytes()
                originals = raw.splitlines()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), sample["sha256"])
                run = self.capture(sample["path"], root, known_truncated=sample["known_truncated"])
                summary = get_log_summary(run, storage=self.storage)
                self.assertEqual(summary["test_name"], "mytest")
                self.assertEqual(summary["provenance"][0]["sha256"], sample["sha256"])
                self.assertEqual(summary["status"], "partial")
                self.assertIn("decode_replacement", {warning["code"] for warning in summary["warnings"]})
                event, = self.search(run, message_id="RNTST")
                response = get_event_context(run, event["event_id"], 1, 1, storage=self.storage)
                loss_count = 0
                for line in response["data"]["lines"]:
                    original = originals[line["log_line_start"] - 1].decode("utf-8", errors="surrogateescape")
                    expected, invalid_sequences = re.subn(r"[\udc80-\udcff]+", "\ufffd", original)
                    self.assertEqual(line["texto_original"], expected)
                    self.assertEqual(line["decoding_lossy"], bool(invalid_sequences))
                    loss_count += bool(invalid_sequences)
                self.assertGreater(loss_count, 0)
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), sample["sha256"])


if __name__ == "__main__":
    unittest.main()
