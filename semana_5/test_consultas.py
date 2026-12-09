"""Pruebas de aceptación de correlación, agrupación y comandos de semana 5."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from semana_2.ingestion import ingest_log
from semana_5.consultas import correlate_monitor_scoreboard, group_related_events
from semana_5.evaluar import ANNOTATIONS, HERE, ROOT, capture_annotated, evaluate


class Week5Tests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=HERE)
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.storage = self.work / "capturas"
        self.annotations = json.loads(ANNOTATIONS.read_bytes())

    def fixture(self, name, text):
        path = self.work / name
        path.write_bytes((text + "\n").encode("utf-8"))
        return path

    def capture(self, paths):
        response = ingest_log(paths, allowed_root=self.work, storage=self.storage)
        self.assertEqual(response["status"], "ok", response["warnings"])
        return response["run_id"]

    def case(self, category, name):
        case = next(item for item in self.annotations[category] if item["id"] == name)
        return capture_annotated(case, self.annotations["fixtures"], self.work).run_id

    def run_cli(self, command, run_id, *options):
        result = subprocess.run([sys.executable, "-B", "-m", "semana_4.logs", command, run_id,
                                 "--storage", str(self.storage), *options],
                                cwd=ROOT, capture_output=True, timeout=30)
        return result.returncode, result.stdout.decode("utf-8"), result.stderr.decode("utf-8")

    def test_complementary_annotations_and_vivado(self):
        report = evaluate(self.work)
        for case in report["correlation"]["cases"]:
            with self.subTest(case=case["id"]):
                self.assertTrue(case["global_correct"], case)
                self.assertEqual(case["classifications_omitted"], [], case)
                self.assertEqual(case["classifications_unexpected"], [], case)
                self.assertEqual(case["differences_observed"], case["differences_expected"], case)
        for window in report["grouping"]["windows"]:
            with self.subTest(window=window["id"]):
                self.assertEqual(window["false_positives"], [], window)
                self.assertEqual(window["omissions"], [], window)
                self.assertEqual(window["propagation_observed"], window["propagation_expected"], window)
                expected = set(window["unrelated_expected_in_window"])
                in_window = set(window["unrelated_observed_in_window"])
                whole_run = set(window["unrelated_observed_in_run"]).intersection(window["universe"])
                self.assertEqual(in_window, expected, window)
                self.assertEqual(whole_run, expected - set(window["only_related_across_window"]), window)
        self.assertEqual(len(report["week_1"]), 5)
        self.assertTrue(all(case["global_correct"] for case in report["week_1"]), report["week_1"])
        self.assertEqual(len(report["vivado"]), 2)
        for case in report["vivado"]:
            with self.subTest(dataset=case["dataset"]):
                if case["status"] == "unavailable":
                    self.skipTest(case["reason"])
                self.assertEqual(case["observed"], "NOT_OBSERVABLE", case)

    def test_correlation_filters_and_cursor_preserve_the_other_side(self):
        run = self.case("correlation", "N03")
        criteria = {"message_id": "MON_PUBLISH"}
        first = correlate_monitor_scoreboard(run, criteria, storage=self.storage, limit=1)["data"]
        self.assertEqual(first["status"], "MATCH")
        self.assertEqual(first["total_matches"], 2)
        self.assertEqual(first["records"][0]["status"], "matched")
        self.assertEqual(first["records"][0]["scoreboard"][0]["log_line_start"], 6)
        second = correlate_monitor_scoreboard(run, criteria, storage=self.storage,
                                               limit=1, cursor=first["next_cursor"])["data"]
        self.assertEqual(second["records"][0]["scoreboard"][0]["log_line_start"], 8)
        self.assertIsNone(second["next_cursor"])
        for changed_filters in ({"message_id": "SCB_RECEIVE"}, None):
            with self.subTest(filters=changed_filters):
                response = correlate_monitor_scoreboard(run, changed_filters, storage=self.storage,
                                                        limit=1, cursor=first["next_cursor"])
                self.assertEqual(response["status"], "invalid_input")

    def test_group_filters_keep_associated_members_and_bind_cursor_to_filters(self):
        run = self.case("groups", "controlled-relations")
        filters = {"severity": "UVM_ERROR"}
        response = group_related_events(run, filters, storage=self.storage, limit=1)
        self.assertEqual(response["status"], "ok")
        first = response["data"]
        self.assertEqual(first["total_matches"], 5)
        self.assertIsNotNone(first["next_cursor"])
        all_matches = group_related_events(run, filters, storage=self.storage)["data"]
        ready, = [group for group in all_matches["groups"]
                  if {ref["log_line_start"] for ref in group["members"]} == {1, 2}]
        self.assertEqual(ready["relation_type"], "signal")
        self.assertIsNone(ready["propagation"])
        second = group_related_events(run, filters, storage=self.storage, limit=1, cursor=first["next_cursor"])["data"]
        self.assertNotEqual(second["groups"], first["groups"])
        rejected = group_related_events(run, {"severity": "UVM_WARNING"}, storage=self.storage,
                                        limit=1, cursor=first["next_cursor"])
        self.assertEqual(rejected["status"], "invalid_input")

    def test_transport_never_pairs_across_files_or_with_incomplete_payload(self):
        monitor = self.fixture("monitor.log", "UVM_INFO @ 1 ns: env.mon [MON_PUBLISH] "
                               "channel=req tid=18 direction=write occurrence=1 segment=0 data=0xa1")
        scoreboard = self.fixture("scoreboard.log", "UVM_INFO @ 2 ns: env.sb [SCB_RECEIVE] "
                                  "channel=req tid=18 direction=write occurrence=1 segment=0 data=0xa1\n"
                                  "UVM_INFO @ 3 ns: env [TRANSPORT_CLOSED] Fully emitted")
        split = self.capture([monitor, scoreboard])
        split_data = correlate_monitor_scoreboard(split, storage=self.storage)["data"]
        self.assertEqual(split_data["status"], "NOT_OBSERVABLE")
        self.assertTrue(all(record["status"] == "ambiguous" for record in split_data["records"]))
        self.assertTrue(all(not record["monitor"] or not record["scoreboard"] for record in split_data["records"]))

        incomplete = self.fixture("incomplete.log", "UVM_INFO @ 1 ns: env.mon [MON_PUBLISH] "
                                   "channel=req tid=18 direction=write occurrence=1 segment=0 data=0xa1\n"
                                   "UVM_INFO @ 2 ns: env.sb [SCB_RECEIVE] "
                                   "channel=req tid=18 direction=write occurrence=1 segment=0\n"
                                   "UVM_INFO @ 3 ns: env [TRANSPORT_CLOSED] Fully emitted")
        run = self.capture(incomplete)
        data = correlate_monitor_scoreboard(run, storage=self.storage)["data"]
        self.assertEqual(data["status"], "NOT_OBSERVABLE")
        record, = data["records"]
        self.assertEqual(record["status"], "ambiguous")
        self.assertEqual(record["differences"], [])

    def test_fpu_profiles_compare_request_and_response_payload_separately(self):
        source = self.fixture("fpu.log", "UVM_INFO @ 1 ns: reporter [FPU_MONITOR_REQ] "
                              "OP=FMUL, OP_A=11(x), OP_B=22(x), IMM=0(x), TID=2(x), FMT=0(d), RM=2(x)\n"
                              "UVM_INFO @ 2 ns: reporter [FPU_SB_REQ] "
                              "OP=FMUL, OP_A=11(x), OP_B=22(x), IMM=0(x), TID=2(x), FMT=0(d), RM=2(x)\n"
                              "UVM_INFO @ 3 ns: reporter [FPU_MONITOR_RSP] TID=2(x), RESULT=10(x), EXCEPTION=0(x)\n"
                              "UVM_INFO @ 4 ns: reporter [FPU_SB_RSP] TID=2(x), RESULT=11(x), EXCEPTION=0(x)\n"
                              "UVM_INFO @ 5 ns: reporter [TRANSPORT_CLOSED] Fully emitted")
        run = self.capture(source)
        data = correlate_monitor_scoreboard(run, storage=self.storage)["data"]
        self.assertEqual(data["status"], "DIVERGENCE")
        records = {record["monitor"][0]["log_line_start"]: record for record in data["records"]}
        self.assertEqual(records[1]["status"], "matched")
        self.assertEqual(records[1]["scoreboard"][0]["log_line_start"], 2)
        self.assertEqual(records[3]["status"], "field_mismatch")
        self.assertEqual(records[3]["scoreboard"][0]["log_line_start"], 4)
        self.assertEqual(records[3]["differences"], [{"field": "result", "monitor": "10(x)", "scoreboard": "11(x)"}])

    def test_unidentified_compatible_receiver_cannot_prove_a_loss(self):
        source = self.fixture("unidentified.log", "UVM_INFO @ 1 ns: env.mon [MON_PUBLISH] "
                              "channel=req tid=1 direction=write occurrence=1 segment=0 data=0xa1\n"
                              "UVM_INFO @ 2 ns: env.sb [SCB_RECEIVE] "
                              "channel=req tid=1 direction=write occurrence=1 segment=0 data=0xa1\n"
                              "UVM_INFO @ 3 ns: env.mon [MON_PUBLISH] "
                              "channel=req tid=2 direction=write occurrence=1 segment=0 data=0xb2\n"
                              "UVM_INFO @ 4 ns: env.sb [SCB_RECEIVE] "
                              "channel=req direction=write occurrence=1 segment=0 data=0xb2\n"
                              "UVM_INFO @ 9 ns: env [TRANSPORT_CLOSED] Fully emitted")
        run = self.capture(source)
        data = correlate_monitor_scoreboard(run, storage=self.storage)["data"]
        self.assertEqual(data["status"], "NOT_OBSERVABLE")
        self.assertEqual(data["counts"]["missing_at_scoreboard"], 0)
        apparent, = [record for record in data["records"]
                     if any(ref["log_line_start"] == 3 for ref in record["monitor"])]
        self.assertEqual(apparent["status"], "ambiguous")

    def test_req_visibility_cannot_prove_a_loss_on_rsp(self):
        source = self.fixture("mixed.log", "UVM_INFO @ 1 ns: env.mon [MON_PUBLISH] "
                              "channel=req tid=1 direction=write occurrence=1 segment=0 data=0xa1\n"
                              "UVM_INFO @ 2 ns: env.sb [SCB_RECEIVE] "
                              "channel=req tid=1 direction=write occurrence=1 segment=0 data=0xa1\n"
                              "UVM_INFO @ 3 ns: env.mon [MON_PUBLISH] "
                              "channel=rsp tid=2 direction=write occurrence=1 segment=0 data=0xb2\n"
                              "UVM_INFO @ 9 ns: env [TRANSPORT_CLOSED] Fully emitted")
        run = self.capture(source)
        data = correlate_monitor_scoreboard(run, storage=self.storage)["data"]
        self.assertEqual(data["status"], "NOT_OBSERVABLE")
        self.assertEqual(data["counts"]["missing_at_scoreboard"], 0)
        apparent, = [record for record in data["records"]
                     if any(ref["log_line_start"] == 3 for ref in record["monitor"])]
        self.assertEqual(apparent["status"], "ambiguous")

    def test_checker_after_reset_does_not_extend_a_previous_transport_group(self):
        source = self.fixture("reset.log", "UVM_INFO @ 1 ns: env.mon [MON_PUBLISH] "
                              "channel=req tid=1 data=1\n"
                              "UVM_INFO @ 2 ns: env.sb [SCB_RECEIVE] channel=req tid=1 data=0\n"
                              "UVM_INFO @ 3 ns: env [RESET] Starting new epoch\n"
                              "UVM_ERROR @ 4 ns: env.checker [TRANSPORT_MISMATCH] "
                              "tid=1 field=data published=1 received=0")
        run = self.capture(source)
        data = group_related_events(run, storage=self.storage)["data"]
        transport, = [item for item in data["groups"] if item["relation_type"] == "transport"]
        self.assertEqual([ref["log_line_start"] for ref in transport["members"]], [1, 2])
        self.assertIn(4, [ref["log_line_start"] for ref in data["unrelated"]["items"]])

    def test_message_id_and_time_match_does_not_bridge_reset(self):
        source = self.fixture("reset_time.log", "UVM_WARNING @ 2 ns: env.mon [RETRY] before reset\n"
                              "UVM_INFO @ 3 ns: env [RESET] Starting new epoch\n"
                              "UVM_ERROR @ 2 ns: env.mon [RETRY] after reset")
        run = self.capture(source)
        data = group_related_events(run, storage=self.storage)["data"]
        self.assertEqual(data["groups"], [])
        self.assertEqual([ref["log_line_start"] for ref in data["unrelated"]["items"]], [1, 3])

    def test_new_cli_commands_render_human_and_json_and_return_query_status(self):
        pair = self.case("correlation", "F04")
        group = self.case("groups", "controlled-relations")
        for command, run, query, human_label in (
                ("correlate", pair, correlate_monitor_scoreboard, "Correlación"),
                ("group", group, group_related_events, "Grupos candidatos")):
            with self.subTest(command=command):
                exit_code, stdout, stderr = self.run_cli(command, run, "--json", "--limit", "1")
                self.assertEqual((exit_code, stderr), (0, ""))
                self.assertEqual(json.loads(stdout), query(run, storage=self.storage, limit=1))
                exit_code, stdout, stderr = self.run_cli(command, run, "--limit", "1")
                self.assertEqual((exit_code, stderr), (0, ""))
                self.assertIn(human_label, stdout)
                self.assertIn(f"E:{run}", stdout)
                exit_code, stdout, _ = self.run_cli(command, run, "--json", "--limit", "0")
                self.assertEqual(exit_code, 2)
                self.assertEqual(json.loads(stdout)["status"], "invalid_input")
        self.assertIn("Eventos sin relación demostrable", self.run_cli("group", group)[1])
        absent = "R-" + "0" * 32
        exit_code, stdout, _ = self.run_cli("correlate", absent, "--json")
        self.assertEqual(exit_code, 1)
        self.assertEqual(json.loads(stdout)["status"], "not_found")


if __name__ == "__main__":
    unittest.main()
