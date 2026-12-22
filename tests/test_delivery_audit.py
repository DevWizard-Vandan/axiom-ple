import json
import tempfile
import unittest
from pathlib import Path
import zipfile
from experiments.audit_delivery import summarize, inspect_export, package_error


class DeliveryAuditTests(unittest.TestCase):
    def test_redacted_failure_categories(self):
        self.assertEqual(package_error("Generator must save a nonempty file to private"), "missing or empty generator output")
        self.assertEqual(package_error("Generator failed: ModuleNotFoundError: private"), "generator ModuleNotFoundError")

    def test_export_partial_and_bad_inner_format(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "output.zip"
            self.assertIn("absent", inspect_export(path)["status"])
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("private.xlsx", b"invalid private data")
                z.writestr("doc.pdf", b"%PDF-example")
                z.writestr("dir/table.csv", b"x,y\n2,4")
            report = inspect_export(path, {"private.xlsx","doc.pdf","table.csv","plan.dxf"})
            self.assertEqual(report["status"], "CRC checked")
            self.assertEqual(report["missing_registered"], 2)
            self.assertEqual(report["missing_types"], {".dxf":1, ".csv":1})
            self.assertEqual(report["unregistered"], 1)
            self.assertFalse(report["members"][0]["office_main_part"])
            self.assertTrue(report["members"][1]["pdf_header"])
            self.assertEqual(report["members"][2]["lines"], 2)
            self.assertNotIn("private", json.dumps(report))
            path.write_bytes(b"broken")
            self.assertEqual(inspect_export(path)["status"], "BadZipFile")

    def test_helper_and_stage_activity_without_content(self):
        with tempfile.TemporaryDirectory() as td:
            agent = Path(td) / "agent"
            agent.mkdir()
            (agent / "axiom-test.txt").write_text("harness: axiom: turn=120 registered=1 failures=11")
            steps = []
            for idx, (name, args, result) in enumerate([
                ("exec", {"command":"def checkpoint(target, stage, members, previous=None): ZipFile"},
                 {"status":"waiting", "missing":["private"]}),
                ("write_file", {"path":"/tmp/axiom-stage-test/private"}, {}),
                ("exec", {"command":"Build a ZIP from exactly the requested staged files"},
                 {"status":"partial", "packed":["private"], "missing":["other"]})]):
                steps.append({"source":"agent", "step_id":idx,
                              "tool_calls":[{"function_name":name, "arguments":args}],
                              "observation":{"results":[{"content":"exit_code=0\n"+json.dumps(result)}]}})
            (agent / "trajectory.json").write_text(json.dumps({"steps":steps}))
            report = summarize(Path(td), "/out/test.zip")
            self.assertEqual(report["zip_helper_calls"], 2)
            self.assertEqual(report["zip_status_counts"], {"waiting":1, "partial":1})
            self.assertEqual(report["last_zip_result"]["packed"], 1)
            self.assertEqual(report["stage_write_steps"], [1])
            self.assertEqual(report["last_turn"]["failures"], 11)
            self.assertEqual(report["possible_packaging_steps"], [])
            self.assertNotIn("private", json.dumps(report))

    def test_absent_capture_is_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            report = summarize(Path(td), "/app/output/submission.zip")
            self.assertFalse(report["capture_available"])
            self.assertNotIn("expected_captured", report)

    def test_capture_contract_and_packaging_are_distinct(self):
        with tempfile.TemporaryDirectory() as td:
            trial = Path(td)
            agent = trial / "agent"
            agent.mkdir()
            (trial / "deliverables").mkdir()
            (trial / "deliverables" / "capture.json").write_text(json.dumps({"files": {}, "skipped": []}))
            expected = "/app/output/submission.zip"
            def step(index, cmd, obs):
                return {"step_id": index, "source": "agent",
                        "tool_calls": [{"function_name": "exec", "arguments": {"command": cmd}}],
                        "observation": {"results": [{"content": obs}]}}
            rows = [{"path": expected, "status": "fail"}]
            steps = [step(1, "def check_contract(items): ZipFile submission.zip /tmp/axiom-stage-example", "exit_code=0\n"+json.dumps(rows)),
                     step(2, "zip -r /tmp/submission.zip data", "exit_code=1\nTypeError: private text"),
                     step(3, "def check_contract(items):", "exit_code=0\n"+json.dumps([{"path":"/tmp/submission.zip","status":"pass"}]))]
            (agent / "trajectory.json").write_text(json.dumps({"steps": steps}))
            report = summarize(trial, expected)
            self.assertEqual(report["contract_checks"], [[1,"exact path","file absent/empty"], [3,"different path","pass"]])
            self.assertEqual(report["stage_reference_steps"], [])
            self.assertEqual(report["possible_packaging_steps"], [2])
            self.assertEqual(report["failed_commands"], {"TypeError": 1})
            self.assertFalse(report["expected_captured"])
            self.assertNotIn("private text", json.dumps(report))
