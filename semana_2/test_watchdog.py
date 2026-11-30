import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from semana_2.ingestion import ingest_log


class WatchdogTests(unittest.TestCase):
    def run_log(self, text):
        with TemporaryDirectory() as directory:
            root=Path(directory)
            (root/"test.log").write_text(text,encoding="utf-8")
            return ingest_log("test.log",allowed_root=root,storage=root/"captures")

    def test_warning_and_watchdog_are_clues_not_fail(self):
        out=self.run_log(
            "UVM_INFO @ 0: reporter [RNTST] Running test example...\n"
            "UVM_WARNING watchdog.sv(9) @ 1: env.monitor [UVM_WATCHDOG] sin progreso\n"
            "    datos adicionales\n"
            "TEST PASSED\n$finish\n")
        self.assertEqual(out["data"]["functional_evidence"]["result"],"PASS")
        clues=out["data"]["diagnostic_clues"]
        self.assertEqual(len(clues),1)
        self.assertEqual(clues[0]["labels"],["UVM_WARNING","UVM_WATCHDOG"])
        self.assertEqual(clues[0]["original_severity"],"UVM_WARNING")
        self.assertEqual(clues[0]["source_line"],9)
        self.assertEqual(clues[0]["component"],"env.monitor")
        self.assertEqual(clues[0]["context_after"][0]["line"],3)
        self.assertFalse(clues[0]["possible_relations"][0]["causal"])

    def test_error_severity_still_fails(self):
        out=self.run_log("UVM_FATAL watchdog.sv(9) @ 2: env.monitor [UVM_WATCHDOG] timeout\n$finish\n")
        self.assertEqual(out["data"]["functional_evidence"]["result"],"FAIL")
        self.assertEqual(out["data"]["diagnostic_clues"][0]["original_severity"],"UVM_FATAL")

    def test_standalone_missing_fields_not_invented(self):
        out=self.run_log("UVM_WATCHDOG: aviso local\nTEST PASSED\n$finish\n")
        clue=out["data"]["diagnostic_clues"][0]
        self.assertIsNone(clue["original_severity"])
        self.assertIsNone(clue["component"])
        self.assertFalse(clue["automatic_fail"])
        self.assertEqual(out["data"]["functional_evidence"]["result"],"PASS")

    def test_summary_mentions_and_lossy_not_clues(self):
        out=self.run_log("UVM_WARNING : 1\n[UVM_WATCHDOG] 2\nComentario: UVM_WATCHDOG\n")
        self.assertEqual(out["data"]["diagnostic_clues"],[])

    def test_ordinary_warning_context_bounded(self):
        out=self.run_log("a\nb\nc\nUVM_WARNING @ 3: env [NOTICE] aviso\nd\ne\nf\n")
        clue=out["data"]["diagnostic_clues"][0]
        self.assertEqual([x["line"] for x in clue["context_before"]],[2,3])
        self.assertEqual([x["line"] for x in clue["context_after"]],[5,6])


if __name__=="__main__":
    unittest.main()

