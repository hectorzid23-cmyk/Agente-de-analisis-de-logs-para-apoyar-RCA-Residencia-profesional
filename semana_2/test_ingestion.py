import hashlib
import io
import json
import os
import re
import time
import unittest
from collections import Counter
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from jsonschema import Draft202012Validator
from semana_2.ingestion import ingest_log

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def validator(name):
    schema = load(HERE / "esquemas" / (name + ".schema.json"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


class IngestionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=HERE)
        self.addCleanup(tmp.cleanup)
        self.storage = Path(tmp.name)
        self.response = validator("ingestion")
        self.line = validator("linea")

    def check_case(self, folder, case):
        source = folder / case["archivo"]
        raw = source.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), case["sha256"])
        self.assertEqual(len(raw), case["bytes"])
        enc = case.get("codificacion_conocida", case.get("codificacion"))
        cut = case.get("prefijo_truncado", False)
        bad = case.get("error_decodificacion_estricta", False)
        out = ingest_log(source, allowed_root=folder, storage=self.storage,
                         metadata={"encoding": enc, "known_truncated": cut})
        self.response.validate(out)
        run = self.storage / out["run_id"]
        self.assertEqual(load(run / "manifest.json"), out)
        p = out["provenance"][0]
        self.assertEqual((run / p["snapshot"]).read_bytes(), raw)
        self.assertEqual(p["sha256"], case["sha256"])
        self.assertEqual(p["log_file"], case["archivo"])
        codes = {w["code"] for w in out["warnings"]}
        self.assertEqual("decode_error" in codes, bad)
        self.assertEqual("known_truncated" in codes, cut)
        self.assertEqual(out["status"], "partial" if bad or cut or "test_name_conflict" in codes else "ok")
        if bad:
            self.assertIsNone(p["records"])
            self.assertEqual(p["line_count"], 0)
            self.assertFalse(list(run.glob("*.jsonl")))
            return None
        codec = "utf-16" if (enc or "").startswith("utf-16") else enc or "utf-8"
        expected = list(io.StringIO(raw.decode(codec), newline=""))
        records = [json.loads(line) for line in (run / p["records"]).read_text(encoding="utf-8").split("\n") if line]
        self.assertEqual(p["line_count"], len(expected))
        self.assertEqual(out["data"]["lines"], len(expected))
        self.assertEqual(p["final_newline"], expected[-1].endswith(("\n", "\r")) if expected else None)
        if "salto_final" in case:
            self.assertEqual(bool(p["final_newline"]), case["salto_final"])
        self.assertEqual(len(records), len(expected))
        for number, (row, original) in enumerate(zip(records, expected), 1):
            self.line.validate(row)
            self.assertEqual((row["log_line_start"], row["log_line_end"]), (number, number))
            self.assertEqual(row["texto_original"] + row["terminador"], original)
            self.assertEqual(row["event_id"], f'{out["run_id"]}:{p["file_id"]}:{number}')
        for observation in out["data"]["test_name_observations"]:
            self.assertIn("UVM_TESTNAME=" if observation["source"] == "UVM_TESTNAME" else "[RNTST]", expected[observation["line"]-1])
            self.assertEqual(observation["event_id"], records[observation["line"]-1]["event_id"])
        for evidence in case.get("evidencia", []):
            for mention in evidence["apariciones"]:
                self.assertEqual(records[mention["linea"]-1]["texto_original"], mention["texto"])
        return expected

    def test_invalid_utf8_marks_offsets_and_keeps_clean_evidence(self):
        source = self.storage / "invalid.log"
        raw = ("señal ".encode() + b"\xff\x82 TEST FAILED\r\n"
               b"+UVM_TESTNAME=demo\rUVM_INFO [RESULT] SUCCESS\n"
               b"\x82 datos \xff\r\n$finish")
        source.write_bytes(raw)
        out = ingest_log(source, allowed_root=self.storage, storage=self.storage)
        self.response.validate(out)
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["test_name"], "demo")
        self.assertEqual(out["data"]["finish"]["count"], 1)
        self.assertEqual(out["data"]["functional_evidence"]["result"], "INDETERMINADO")
        self.assertFalse(out["data"]["functional_evidence"]["failures"])
        warns = [w for w in out["warnings"] if w["code"] == "decode_replacement"]
        self.assertEqual([(w["line"], w["byte_offset"], w["byte_length"]) for w in warns],
                         [(1, 7, 2), (4, raw.index(b"\x82 datos"), 1),
                          (4, raw.rindex(b"\xff"), 1)])
        run = self.storage / out["run_id"]
        prov = out["provenance"][0]
        self.assertEqual((run / prov["snapshot"]).read_bytes(), raw)
        rows = [json.loads(row) for row in (run / prov["records"]).read_text(encoding="utf-8").splitlines()]
        for row in rows:
            self.line.validate(row)
        self.assertEqual([row["terminador"] for row in rows], ["\r\n", "\r", "\n", "\r\n", ""])
        self.assertEqual([row["log_line_start"] for row in rows if row.get("decoding_lossy")], [1, 4])
        self.assertEqual(rows[0]["texto_original"], "señal � TEST FAILED")
        source.write_bytes(raw + b"\nUVM_ERROR [CHECK] mismatch\n")
        failed = ingest_log(source, allowed_root=self.storage, storage=self.storage)
        self.assertEqual(failed["data"]["functional_evidence"]["result"], "FAIL")

    def test_real_cvfpu_invalid_bytes(self):
        folder = ROOT / "pruebas_archivos_reales_logs"
        source = folder / "fpu_random_test_seed1.log.txt"
        out = ingest_log(source, allowed_root=folder, storage=self.storage)
        self.response.validate(out)
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["test_name"], "fpu_random_test")
        self.assertEqual(out["data"]["finish"]["count"], 1)
        self.assertEqual([w["line"] for w in out["warnings"] if w["code"] == "decode_replacement"],
                         [28, 49, 59, 222])
        prov = out["provenance"][0]
        run = self.storage / out["run_id"]
        self.assertEqual((run / prov["snapshot"]).read_bytes(), source.read_bytes())
        rows = [json.loads(row) for row in (run / prov["records"]).read_text(encoding="utf-8").splitlines()]
        for tag in ("FPU_MONITOR_REQ", "FPU_SB_REQ", "FPU_MONITOR_RSP", "FPU_SB_RSP"):
            self.assertEqual(sum(row["texto_original"].startswith("UVM_INFO ") and
                                 f"[{tag}]" in row["texto_original"] and not row.get("decoding_lossy")
                                 for row in rows), 20)

    def test_43_robustez(self):
        folder = ROOT / "pruebas_robustez_logs"
        cases = load(folder / "manifest.json")["casos"]
        self.assertEqual(len(cases), 43)
        groups = {}
        for case in cases:
            with self.subTest(case=case["archivo"]):
                lines = self.check_case(folder, case)
                group = case["grupo_texto_equivalente"]
                if group:
                    self.assertEqual(lines, groups.setdefault(group, lines))

    def test_8_funcionales_y_2_controles_solo_lectura(self):
        folder = ROOT / "pruebas_funcionales_logs"
        cases = load(folder / "manifest.json")["casos"]
        self.assertEqual(len(cases), 10)
        for case in cases:
            with self.subTest(case=case["archivo"]):
                self.assertEqual(case["esperado"]["lectura"], "OK")
                self.assertIsNotNone(self.check_case(folder, case))

    def test_fichas_semana_1(self):
        directory = ROOT / "semana_1" / "etiquetas"
        cases = sorted(directory.glob("C*.json"))
        self.assertEqual(len(cases), 5)
        total = 0
        for path in cases:
            with self.subTest(case=path.name):
                case = load(path)
                source = (directory / case["fuente"]["log_file"]).resolve()
                out = ingest_log(source, allowed_root=ROOT, storage=self.storage)
                self.response.validate(out)
                p = out["provenance"][0]
                self.assertEqual(p["sha256"], case["fuente"]["sha256_local"])
                rows = [json.loads(s) for s in (self.storage / out["run_id"] / p["records"]).read_text(encoding="utf-8").split("\n") if s]
                for event in case["eventos"]:
                    start, end = event["log_line_start"], event["log_line_end"]
                    self.assertEqual("\n".join(row["texto_original"] for row in rows[start-1:end]),
                                     event["texto_original"])
                    total += 1
        self.assertEqual(total, 24)

    def test_autorizacion_y_publicacion(self):
        root = self.storage / "entrada"
        root.mkdir()
        outdir = self.storage / "salida"
        outside = self.storage / "externo.log"
        outside.write_text("externo", encoding="utf-8")
        denied = ingest_log("../externo.log", allowed_root=root, storage=outdir)
        self.response.validate(denied)
        self.assertEqual(denied["status"], "invalid_input")
        self.assertFalse(outdir.exists())
        for i in (1, 2):
            (root / f"{i}.log").write_text(f'+UVM_TESTNAME="test_{i}"', encoding="utf-8")
        kwargs = dict(allowed_root=root, storage=outdir)
        a = ingest_log(["1.log", "2.log"], **kwargs)
        b = ingest_log(["1.log", "2.log"], **kwargs)
        self.response.validate(a)
        self.assertNotEqual(a["run_id"], b["run_id"])
        self.assertIsNone(a["test_name"])
        self.assertEqual(a["status"], "partial")
        self.assertEqual({x["value"] for x in a["data"]["test_name_observations"]}, {"test_1", "test_2"})
        self.assertNotIn("known_truncated", {w["code"] for w in a["warnings"]})
        self.assertEqual(ingest_log("1.log", **kwargs)["test_name"], "test_1")

    def test_bom_automatico_y_terminadores_mixtos(self):
        root = self.storage / "entrada"
        root.mkdir()
        source = root / "mixto.log"
        source.write_bytes("señal\r\n\rtexto\nfin".encode("utf-16"))
        out = ingest_log(source, allowed_root=root, storage=self.storage / "salida")
        self.response.validate(out)
        p = out["provenance"][0]
        self.assertEqual(out["status"], "ok")
        self.assertIn(p["encoding"], {"utf-16-le", "utf-16-be"})
        self.assertIs(p["final_newline"], False)
        rows = [json.loads(s) for s in (self.storage / "salida" / out["run_id"] / p["records"]).read_text(encoding="utf-8").split("\n") if s]
        self.assertEqual([(x["texto_original"], x["terminador"]) for x in rows],
                         [("señal", "\r\n"), ("", "\r"), ("texto", "\n"), ("fin", "")])


    def test_ajustes_semana_2(self):
        root = self.storage / "entrada"
        root.mkdir()
        source = root / "caso.log"
        log = (
            "+UVM_TESTNAME=solicitado +UVM_VERBOSITY=UVM_LOW\n"
            "UVM_INFO @ 0: reporter [RNTST] Running test ejecutado...\n"
            "UVM_INFO @ 1: monitor [DETAIL] primera\n"
            "    segunda\n"
            "DISPLAY: cabecera\n"
            "    cuerpo\n"
            "UVM_INFO @ 2: reporter [TEST_RESULT] TEST PASSED\n"
            "$finish called at time : 9 ns\n"
        )
        kwargs = dict(allowed_root=root, storage=self.storage / "salida")
        source.write_text(log, encoding="utf-8")
        a = ingest_log(source, **kwargs)
        self.response.validate(a)
        self.assertEqual(a["test_name"], "ejecutado")
        self.assertIn("test_name_conflict", {w["code"] for w in a["warnings"]})
        self.assertEqual(a["data"]["verbosity"]["roles"]["monitor"]["status"], "low")
        self.assertEqual(a["data"]["verbosity"]["roles"]["scoreboard"]["status"], "sufficient")
        self.assertFalse(a["data"]["verbosity"]["adjustment_applied"])
        self.assertEqual(a["data"]["finish"]["count"], 1)
        spans = kwargs["storage"] / a["run_id"] / a["provenance"][0]["multiline_records"]
        groups = [json.loads(x) for x in spans.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(x["kind"], x["log_line_start"], x["log_line_end"]) for x in groups],
                         [("uvm_info", 3, 4), ("display", 5, 6)])
        for content, expected in [
            (log.replace("solicitado", "ejecutado"), "PASS"),
            (log.replace("solicitado", "ejecutado").replace("$finish called at time : 9 ns", ""), "INDETERMINADO"),
            ("$finish\n", "INDETERMINADO"),
            ("UVM_FATAL @ 4: scoreboard [BAD] fallo\n$finish\n", "FAIL"),
            ("TEST PASSED\n$finish\n# Errors: 2\n", "FAIL"),
        ]:
            with self.subTest(expected=expected):
                source.write_text(content, encoding="utf-8")
                b = ingest_log(source, **kwargs)
                self.assertEqual(b["data"]["functional_evidence"]["result"], expected)



    def test_niveles_uvm_y_overrides(self):
        source = self.storage / "verbosity.log"
        levels = {"UVM_NONE": 0, "UVM_LOW": 100, "UVM_MEDIUM": 200,
                  "UVM_HIGH": 300, "UVM_FULL": 400, "UVM_DEBUG": 500, "350": 350}
        for declared, expected in levels.items():
            with self.subTest(level=declared):
                source.write_text(f"# xsim -testplusarg UVM_VERBOSITY={declared}\n", encoding="utf-8")
                out = ingest_log(source, allowed_root=self.storage, storage=self.storage)
                self.response.validate(out)
                result = out["data"]["verbosity"]
                self.assertEqual(result["global_declared"], expected)
                self.assertEqual(result["roles"]["monitor"]["estimated"], expected)
                self.assertFalse(result["adjustment_applied"])
        source.write_text("+UVM_VERBOSITY=UVM_DEBUG\n"
                          "+uvm_set_verbosity=uvm_test_top.env.*,ID,UVM_LOW,run\n", encoding="utf-8")
        out = ingest_log(source, allowed_root=self.storage, storage=self.storage)
        result = out["data"]["verbosity"]
        self.assertEqual(result["global_declared"], 500)
        self.assertTrue(all(r["status"] == "unknown" for r in result["roles"].values()))

    def test_resumen_vivado_y_diagnosticos_fuera_de_uvm(self):
        source = self.storage / "xsim.log"
        summary = ("--- UVM Report Summary ---\nUVM_INFO : 6\nUVM_WARNING : 1\n"
                   "UVM_ERROR : 0\nUVM_FATAL : 0\n$finish called at time : 30 ns\n")
        for prefix, expected in [
            ("", "INDETERMINADO"),
            ("UVM_WARNING @ 0: reporter [WARN] aviso\n", "INDETERMINADO"),
            ("ERROR: $cast failed in File: my_monitor.sv Line: 25\n", "FAIL"),
            ("Error: ASSERT FAIL: invalid htrans value\n", "INDETERMINADO"),
            ("UVM_FATAL @ 0: reporter [INVTST] test no registrado\n", "FAIL"),
        ]:
            with self.subTest(prefix=prefix):
                source.write_text(prefix + summary, encoding="utf-8")
                out = ingest_log(source, allowed_root=self.storage, storage=self.storage)
                self.response.validate(out)
                self.assertEqual(out["status"], "ok")
                self.assertEqual(out["data"]["functional_evidence"]["result"], expected)

    def test_assertions_pendientes_de_rca_y_prioridad_de_fallos_explicitos(self):
        source = self.storage / "assertions.log"
        success = "TEST PASSED\n$finish\n"
        assertion = "Error: ASSERT FAIL: invalid htrans value\n"
        cases = [
            (assertion, "INDETERMINADO"),
            (assertion + success, "INDETERMINADO"),
            (success + assertion, "INDETERMINADO"),
            (assertion + success + "# Errors: 2\n", "INDETERMINADO"),
            ("# ** Error: Assertion req_ack failed. Time: 40 ns.\n" + success, "INDETERMINADO"),
            ("%Error: dut.sv:25: Assertion failed in TOP.dut\n" + success, "INDETERMINADO"),
            ("Error: Assertion violation\n" + success, "INDETERMINADO"),
            (assertion + "UVM_ERROR @ 0: sb [CHECK] mismatch\n" + success, "FAIL"),
            ("UVM_ERROR @ 0: sb [ASSERT_FAILED] req_ack failed\n" + success, "FAIL"),
            (assertion + "UVM_FATAL @ 0: sb [BAD] abort\n" + success, "FAIL"),
            (assertion + "TEST FAILED\n" + success, "FAIL"),
            (assertion + "ERROR: $cast failed in File: monitor.sv Line: 25\n" + success, "FAIL"),
        ]
        for content, expected in cases:
            with self.subTest(content=content):
                source.write_text(content, encoding="utf-8")
                out = ingest_log(source, allowed_root=self.storage, storage=self.storage)
                self.response.validate(out)
                functional = out["data"]["functional_evidence"]
                self.assertEqual(out["status"], "ok")
                self.assertEqual(functional["result"], expected)
                self.assertTrue(functional["assertions"])
                self.assertIn("assertion_requires_review", {w["code"] for w in out["warnings"]})
                rows = content.splitlines()
                for ref in functional["assertions"]:
                    self.assertIn("assert", rows[ref["line"] - 1].lower())
                    self.assertEqual(ref["event_id"], f'{out["run_id"]}:F0001:{ref["line"]}')
                self.assertEqual(load(self.storage / out["run_id"] / "manifest.json"), out)
        source.write_text("TEST PASSED\n$finish\n", encoding="utf-8")
        out = ingest_log(source, allowed_root=self.storage, storage=self.storage)
        self.assertEqual(out["data"]["functional_evidence"]["result"], "PASS")
        self.assertEqual(out["data"]["functional_evidence"]["assertions"], [])

    def test_assertion_y_error_de_otro_archivo(self):
        (self.storage / "xsim.log").write_text("Error: ASSERT FAIL: req_ack\nTEST PASSED\n$finish\n",
                                               encoding="utf-8")
        (self.storage / "tool.log").write_text("Errors: 2\n", encoding="utf-8")
        out = ingest_log(["xsim.log", "tool.log"], allowed_root=self.storage, storage=self.storage)
        self.response.validate(out)
        evidence = out["data"]["functional_evidence"]
        self.assertEqual(evidence["result"], "FAIL")
        self.assertEqual(evidence["assertions"][0]["file_id"], "F0001")
        self.assertEqual(evidence["failures"][0]["file_id"], "F0002")

    def test_error_de_procesamiento_no_publica_captura_incompleta(self):
        source = self.storage / "xsim.log"
        raw = b"UVM_INFO @ 0: reporter [RNTST] Running test demo...\n"
        source.write_bytes(raw)
        destination = self.storage / "capturas"
        with patch("semana_2.ingestion.scan", side_effect=OSError("fallo de almacenamiento")):
            with self.assertRaises(OSError):
                ingest_log(source, allowed_root=self.storage, storage=destination)
        self.assertEqual(list(destination.iterdir()), [])
        self.assertEqual(source.read_bytes(), raw)
        out = ingest_log(source, allowed_root=self.storage, storage=destination)
        self.response.validate(out)
        self.assertEqual(out["status"], "ok")

    def test_publicacion_reintenta_bloqueos_transitorios_de_windows(self):
        source = self.storage / "xsim.log"
        source.write_bytes(b"$finish\n")
        original_rename = Path.rename
        for code in (5, 32, 33):
            with self.subTest(winerror=code):
                error = PermissionError("archivo temporalmente ocupado")
                error.winerror = code

                def blocked_once(stage, destination):
                    if rename.call_count == 1:
                        raise error
                    return original_rename(stage, destination)

                with patch("semana_2.ingestion.Path.rename", autospec=True,
                           side_effect=blocked_once) as rename, patch("semana_2.ingestion.time.sleep") as sleep:
                    out = ingest_log(source, allowed_root=self.storage, storage=self.storage)
                self.assertEqual(rename.call_count, 2)
                sleep.assert_called_once_with(0.05)
                self.assertEqual(load(self.storage / out["run_id"] / "manifest.json"), out)

    def test_publicacion_propaga_bloqueo_persistente_y_otros_errores(self):
        source = self.storage / "xsim.log"
        source.write_bytes(b"$finish\n")
        destination = self.storage / "capturas"
        for code, attempts in ((5, 6), (None, 1)):
            with self.subTest(winerror=code):
                error = PermissionError("acceso denegado")
                error.winerror = code
                with patch("semana_2.ingestion.Path.rename", side_effect=error) as rename, (
                        patch("semana_2.ingestion.time.sleep")) as sleep:
                    with self.assertRaises(PermissionError):
                        ingest_log(source, allowed_root=self.storage, storage=destination)
                self.assertEqual(rename.call_count, attempts)
                self.assertEqual(sleep.call_count, attempts - 1)
                self.assertEqual(list(destination.iterdir()), [])


class VivadoCorpusTests(unittest.TestCase):
    """Integración exhaustiva con los logs indexados en los dos lotes externos.

    RCA_DATOS_EXTERNOS permite cambiar la ubicación de Archivos-adicionales-residencia.
    RCA_INFORME_INGESTION guarda el resultado detallado en una ruta del proyecto.
    Cada captura temporal se elimina antes de pasar al siguiente archivo.
    """

    report = {}

    @classmethod
    def setUpClass(cls):
        cls.report = {}
        cls.response_validator = validator("ingestion")
        cls.line_validator = validator("linea")
        location = os.environ.get("RCA_DATOS_EXTERNOS")
        cls.datasets = Path(location) if location else ROOT.parent / "Archivos-adicionales-residencia"
        cls.datasets = cls.datasets.resolve()
        if os.name == "nt" and not str(cls.datasets).startswith("\\\\?\\"):
            cls.datasets = Path("\\\\?\\" + str(cls.datasets))
        report_path = os.environ.get("RCA_INFORME_INGESTION")
        cls.report_path = (ROOT / report_path).resolve() if report_path else None
        if cls.report_path and not cls.report_path.is_relative_to(ROOT):
            raise ValueError("El informe de pruebas debe quedar dentro del proyecto principal")

    @classmethod
    def tearDownClass(cls):
        if cls.report_path:
            cls.report_path.write_text(json.dumps(cls.report, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")

    def check_log(self, folder, item, cases):
        source = folder / item["path"]
        raw = source.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        self.assertEqual(digest, item["sha256"])
        self.assertEqual(len(raw), item["bytes"])
        truncated = item.get("known_truncated", False)
        with TemporaryDirectory(dir=HERE) as storage:
            out = ingest_log(item["path"], allowed_root=folder, storage=storage,
                             metadata={"known_truncated": truncated})
            self.response_validator.validate(out)
            self.assertNotEqual(out["status"], "invalid_input")
            run = Path(storage) / out["run_id"]
            self.assertEqual(load(run / "manifest.json"), out)
            prov = out["provenance"][0]
            self.assertEqual(prov["log_file"], item["path"])
            self.assertEqual(prov["sha256"], digest)
            self.assertEqual(prov["bytes"], len(raw))
            self.assertEqual((run / prov["snapshot"]).read_bytes(), raw)
            warnings = Counter(w["code"] for w in out["warnings"])
            self.assertEqual(bool(warnings["known_truncated"]), truncated)
            partial = any(warnings[code] for code in
                          ("decode_error", "decode_replacement", "known_truncated", "test_name_conflict"))
            self.assertEqual(out["status"], "partial" if partial else "ok")
            evidence = (out["data"]["test_name_observations"] +
                        out["data"]["verbosity"]["observations"] +
                        out["data"]["finish"]["evidence"] +
                        out["data"]["functional_evidence"]["success"] +
                        out["data"]["functional_evidence"]["failures"] +
                        out["data"]["functional_evidence"]["assertions"] +
                        out["data"]["functional_evidence"]["error_counts"])
            references = {e["line"] for e in evidence}
            referenced_rows = {}
            if prov["records"] is None:
                self.assertTrue(warnings["decode_error"])
                self.assertEqual(prov["line_count"], 0)
                self.assertFalse(list(run.glob("*.jsonl")))
            else:
                # Comparing the complete expected dictionary validates every row's fields.
                # JSON Schema additionally checks representative clean and damaged rows.
                with (run / prov["snapshot"]).open(encoding=prov["encoding"],
                         errors="surrogateescape", newline="") as original, (
                         run / prov["records"]).open(encoding="utf-8") as records:
                    number = 0
                    damaged = False
                    final = None
                    byte_offset = 0
                    replacements = []
                    for number, (text, encoded_row) in enumerate(zip_longest(original, records), 1):
                        self.assertIsNotNone(text)
                        if number == 1 and prov["encoding"].startswith("utf-16"):
                            text = text.removeprefix("\ufeff")
                            if not text:
                                self.assertIsNone(encoded_row)
                                number = 0
                                break
                        self.assertIsNotNone(encoded_row)
                        body = text.rstrip("\r\n")
                        terminator = text[len(body):]
                        expected = dict(schema_version=out["schema_version"], kind="raw_line",
                                        run_id=out["run_id"], event_id=f'{out["run_id"]}:F0001:{number}',
                                        file_id="F0001", log_file=item["path"], log_line_start=number,
                                        log_line_end=number, texto_original=body, terminador=terminator)
                        lossy = re.search(r"[\udc80-\udcff]+", body)
                        if lossy:
                            expected["texto_original"] = re.sub(r"[\udc80-\udcff]+", "\ufffd", body)
                            expected["decoding_lossy"] = True
                            for match in re.finditer(r"[\udc80-\udcff]+", body):
                                offset = byte_offset + len(body[:match.start()].encode("utf-8", "surrogateescape"))
                                replacements.append((number, offset, match.end() - match.start()))
                        if prov["encoding"] == "utf-8":
                            byte_offset += len(text.encode("utf-8", "surrogateescape"))
                        row = json.loads(encoded_row)
                        self.assertEqual(row, expected)
                        if number == 1 or (lossy and not damaged):
                            self.line_validator.validate(row)
                        damaged |= bool(lossy)
                        final = bool(terminator)
                        if number in references:
                            self.assertFalse(lossy)
                            referenced_rows[number] = row
                    if number:
                        self.line_validator.validate(row)
                self.assertEqual(prov["line_count"], number)
                self.assertEqual(out["data"]["lines"], number)
                self.assertEqual(prov["final_newline"], final)
                self.assertEqual([(w["line"], w["byte_offset"], w["byte_length"])
                                  for w in out["warnings"] if w["code"] == "decode_replacement"],
                                 replacements)
                self.assertEqual(set(referenced_rows), references)
                for ref in evidence:
                    self.assertEqual(ref["file_id"], "F0001")
                    self.assertEqual(ref["event_id"], referenced_rows[ref["line"]]["event_id"])
                # Candidate multiline blocks must reconstruct the same physical interval.
                with (run / prov["records"]).open(encoding="utf-8") as records, (
                        run / prov["multiline_records"]).open(encoding="utf-8") as spans:
                    position = 0
                    for encoded_span in spans:
                        span = json.loads(encoded_span)
                        start, end = span["log_line_start"], span["log_line_end"]
                        self.assertGreater(start, position)
                        self.assertGreater(end, start)
                        lines = []
                        while position < end:
                            row = json.loads(next(records))
                            position += 1
                            if position >= start:
                                self.assertFalse(row.get("decoding_lossy"))
                                lines.append(row["texto_original"])
                        self.assertEqual(span["lines"], lines)
                        self.assertEqual(span["event_id"], f'{out["run_id"]}:F0001:{start}')
                for case in cases:
                    if case["status"] == "UVM_ERROR":
                        self.assertEqual(out["data"]["functional_evidence"]["result"], "FAIL")
                    if case.get("uvm_testname"):
                        self.assertEqual(out["test_name"], case["uvm_testname"])
                    if "verbosity" in case:
                        level = {"UVM_LOW": 100, "UVM_MEDIUM": 200, "UVM_HIGH": 300,
                                 "UVM_FULL": 400, "UVM_DEBUG": 500}[case["verbosity"]]
                        self.assertEqual(out["data"]["verbosity"]["global_declared"], level)
                if truncated or partial:
                    self.assertNotEqual(out["data"]["functional_evidence"]["result"], "PASS")
            # Re-read the source after ingestion and verification to detect any modification.
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), digest)
            return dict(path=item["path"], sha256=digest, bytes=len(raw),
                        lines=prov["line_count"], status=out["status"], warnings=dict(warnings),
                        functional_result=out["data"]["functional_evidence"]["result"],
                        test_name=out["test_name"],
                        verbosity=out["data"]["verbosity"]["global_declared"],
                        finish_count=out["data"]["finish"]["count"],
                        failure_evidence=len(out["data"]["functional_evidence"]["failures"]),
                        assertion_evidence=len(out["data"]["functional_evidence"]["assertions"]),
                        reference_statuses=sorted({c["status"] for c in cases}),
                        known_truncated=truncated)

    def check_dataset(self, name):
        folder = self.datasets / name
        if not folder.is_dir():
            self.skipTest(f"Conjunto externo ausente: {folder}")
        index_file = folder / "indice_logs.json"
        index_bytes = index_file.read_bytes()
        index = load(index_file)
        self.assertEqual(dict(Counter(c["status"] for c in index["cases"])), index["counts"])
        summary = load(folder / index["source_summary"])
        self.assertEqual(summary["counts"], index["counts"])
        summary_cases = {c["test"]: c for c in summary["results"]}
        files, simulation_cases = {}, {}
        for case in index["cases"]:
            self.assertEqual(load(folder / case["verdict"]), summary_cases[case["test"]])
            self.assertEqual(case["status"], summary_cases[case["test"]]["status"])
            for entry in case["logs"]:
                existing = files.setdefault(entry["path"], entry)
                self.assertEqual(existing, entry)
                if entry["path"].endswith("/xsim.log"):
                    simulation_cases.setdefault(entry["path"], []).append(case)
        for entry in index["historical_candidates"] + index.get("auxiliary_result_logs", []):
            existing = files.setdefault(entry["path"], entry)
            self.assertEqual(existing["sha256"], entry["sha256"])
        indexed_logs = len(files)

        def traversal_error(error):
            raise error

        # Include journals, empty logs and binary tool outputs omitted by the curated indices.
        for directory, _, names in os.walk(folder, onerror=traversal_error):
            for filename in names:
                source = Path(directory) / filename
                if source.suffix.lower() not in {".log", ".out", ".rpt", ".lst", ".jou"} and filename != "transcript":
                    continue
                path = source.relative_to(folder).as_posix()
                if path not in files:
                    raw = source.read_bytes()
                    files[path] = dict(path=path, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        report = dict(cases=len(index["cases"]), reference_counts=index["counts"],
                      unique_logs=len(files), indexed_logs=indexed_logs,
                      additional_logs=len(files) - indexed_logs, simulation_logs=len(simulation_cases),
                      files=[], errors=[])
        self.report[name] = report
        started = time.monotonic()
        for path, entry in files.items():
            with self.subTest(dataset=name, log=path):
                try:
                    report["files"].append(self.check_log(folder, entry, simulation_cases.get(path, [])))
                except Exception as exc:
                    report["errors"].append(dict(path=path, error=str(exc)))
                    raise
        self.assertEqual(index_file.read_bytes(), index_bytes)
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
        report["capture_counts"] = dict(Counter(f["status"] for f in report["files"]))
        report["functional_counts"] = dict(Counter(f["functional_result"] for f in report["files"]))
        report["total_lines"] = sum(f["lines"] for f in report["files"])
        report["total_bytes"] = sum(f["bytes"] for f in report["files"])

    def test_datos_crudos_vivado(self):
        self.check_dataset("uvm_projects_vivado")

    def test_assertions_reales_en_ejecuciones_etiquetadas_pass(self):
        checked = Counter()
        for name in ("uvm_projects_vivado", "uvm_projects_vivado_variants"):
            folder = self.datasets / name
            if not folder.is_dir():
                self.skipTest(f"Conjunto externo ausente: {folder}")
            for case in load(folder / "indice_logs.json")["cases"]:
                assertion_case = case["test"].startswith(("bvsnithin__SRAM-Func-Verification-UVM",
                    "amamory-verification__uvm-basics__booth_mult2_top__neg_test__"))
                cast_case = case["test"].startswith("amamory-verification__uvm-basics__basic_top")
                if case["status"] != "PASS" or not (assertion_case or cast_case):
                    continue
                with self.subTest(dataset=name, case=case["test"]), TemporaryDirectory(dir=HERE) as storage:
                    item = next(log for log in case["logs"] if log["path"].endswith("/xsim.log"))
                    source = folder / item["path"]
                    digest = hashlib.sha256(source.read_bytes()).hexdigest()
                    self.assertEqual(digest, item["sha256"])
                    out = ingest_log(item["path"], allowed_root=folder, storage=storage)
                    self.response_validator.validate(out)
                    functional = out["data"]["functional_evidence"]
                    self.assertEqual(functional["result"], "INDETERMINADO" if assertion_case else "FAIL")
                    self.assertEqual(bool(functional["assertions"]), assertion_case)
                    self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), digest)
                    checked["assertions" if assertion_case else "cast"] += 1
        self.assertEqual(checked, {"assertions": 21, "cast": 11})

    def test_ingestion_vivado_multietapa(self):
        folder = self.datasets / "uvm_projects_vivado_variants"
        if not folder.is_dir():
            self.skipTest(f"Conjunto externo ausente: {folder}")
        index = load(folder / "indice_logs.json")
        for status in ("PASS", "UVM_ERROR"):
            case = next(c for c in index["cases"] if c["status"] == status)
            with self.subTest(status=status), TemporaryDirectory(dir=HERE) as storage:
                paths = [entry["path"] for entry in case["logs"]]
                out = ingest_log(paths, allowed_root=folder, storage=storage)
                self.response_validator.validate(out)
                self.assertEqual(out["data"]["files_processed"], 3)
                self.assertEqual(out["test_name"], case["uvm_testname"])
                self.assertEqual(out["data"]["lines"], sum(p["line_count"] for p in out["provenance"]))
                self.assertEqual(out["data"]["functional_evidence"]["result"],
                                 "FAIL" if status == "UVM_ERROR" else "INDETERMINADO")
                for entry, prov in zip(case["logs"], out["provenance"]):
                    original = (folder / entry["path"]).read_bytes()
                    snapshot = Path(storage) / out["run_id"] / prov["snapshot"]
                    self.assertEqual(snapshot.read_bytes(), original)
                    self.assertEqual(prov["sha256"], entry["sha256"])

    def test_variantes_vivado(self):
        self.check_dataset("uvm_projects_vivado_variants")


if __name__ == "__main__":
    unittest.main()
