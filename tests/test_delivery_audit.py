import json
import tempfile
import unittest
from pathlib import Path
from experiments.audit_delivery import summarize


class DeliveryAuditTests(unittest.TestCase):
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
            steps = [step(1, "def check_contract(items): ZipFile submission.zip", "exit_code=0\n"+json.dumps(rows)),
                     step(2, "zip -r /tmp/submission.zip data", "exit_code=1\nTypeError: private text"),
                     step(3, "def check_contract(items):", "exit_code=0\n"+json.dumps([{"path":"/tmp/submission.zip","status":"pass"}]))]
            (agent / "trajectory.json").write_text(json.dumps({"steps": steps}))
            report = summarize(trial, expected)
            self.assertEqual(report["contract_checks"], [[1,"exact path","file absent/empty"], [3,"different path","pass"]])
            self.assertEqual(report["possible_packaging_steps"], [2])
            self.assertEqual(report["failed_commands"], {"TypeError": 1})
            self.assertFalse(report["expected_captured"])
            self.assertNotIn("private text", json.dumps(report))
