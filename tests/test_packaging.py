import json
import os
from pathlib import Path
import shlex
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import harness
from task_package import checkpoint


class PackagingTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.stage = Path(t.name) / "stage"
        self.stage.mkdir()
        self.out = Path(t.name) / "delivery" / "example.zip"

    def test_empty_partial_complete_and_preservation(self):
        members = ["memo.txt", "data/table.csv"]
        self.assertEqual(checkpoint(self.out, self.stage, members)["status"], "waiting")
        self.assertFalse(self.out.exists())
        (self.stage / "memo.txt").write_text("Measured length 10 mm")
        (self.stage / "scratch.py").write_text("ignored")
        a = checkpoint(self.out, self.stage, members)
        self.assertEqual(a["missing"], ["data/table.csv"])
        self.assertEqual(a["status"], "partial")
        (self.stage / "data").mkdir()
        (self.stage / "data/table.csv").write_text("length,unit\n10,mm\n")
        b = checkpoint(self.out, self.stage, members, a["digest"])
        self.assertEqual(b["status"], "complete")
        with zipfile.ZipFile(self.out) as z:
            self.assertEqual(z.namelist(), members)
            self.assertIsNone(z.testzip())
        original = self.out.read_bytes()
        (self.stage / "memo.txt").write_text("")
        self.assertEqual(checkpoint(self.out, self.stage, members, b["digest"])["status"], "preserved")
        self.assertEqual(original, self.out.read_bytes())

    def test_external_archive_never_replaced(self):
        self.out.parent.mkdir()
        self.out.write_bytes(b"existing")
        (self.stage / "a").write_text("new")
        self.assertEqual(checkpoint(self.out, self.stage, ["a"])["status"], "external")
        self.assertEqual(self.out.read_bytes(), b"existing")

    def test_prepare_validates_before_creating_directories(self):
        for members in [["nested/a", "../bad"], ["nested/a", "nested"]]:
            with self.assertRaises(ValueError):
                checkpoint(self.out, self.stage, members, prepare=True)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_bad_members(self):
        for members in [["../private"], ["/absolute"], ["a", "a"], ["..\\bad"], ["."], ["C:/bad"], []]:
            with self.assertRaises(ValueError):
                checkpoint(self.out, self.stage, members)
        self.assertFalse(self.out.exists())


class SyntheticTask:
    workdir = "/app"
    final_message = ""
    limits = {}
    instruction = "Package a calculation in a ZIP."
    mcp_servers = []

    def __init__(self, root):
        self.root = Path(root)

    def time_left(self):
        return 3000

    async def log(self, line):
        pass

    async def write_file(self, path, content, append=False):
        target = self.root / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        return target.stat().st_size

    async def exec(self, command, timeout):
        from task_contract import check_contract
        argv = shlex.split(command)
        params = json.loads(argv[-1])
        if "def checkpoint(" in argv[2]:
            for key in ("target", "stage"):
                params[key] = self.root / params[key].lstrip("/")
            result = checkpoint(**params)
        else:
            rows = [{**item, "path": str(self.root / item["path"].lstrip("/"))} for item in params]
            result = check_contract(rows)
            for row, item in zip(result, params):
                row["path"] = item["path"]
        return {"exit_code": 0, "output": json.dumps(result)}


class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_manual_zip_is_explicit(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, AXIOM_STAGE_ZIP="1"):
            a = harness.AxiomAgent(SyntheticTask(td), "full")
            result = json.loads(await a.run_tool("set_deliverables", {"items":[{"path":"/out/report.zip"}]}))
            self.assertIn("inactive", result["next"])
            self.assertNotIn("stage", result["registered"][0])
            self.assertEqual(list(Path(td).iterdir()), [])

    async def test_real_file_through_contract_and_compaction(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, AXIOM_STAGE_ZIP="1"):
            a = harness.AxiomAgent(SyntheticTask(td), "full")
            a.rolling_context = True
            a.messages = [{"role":"system","content":"test"},{"role":"user","content":"test"}]
            registration = json.loads(await a.run_tool("set_deliverables", {"items":[
                {"path":"/output/test.zip","members":["summary.csv","nested/report.txt"]}]}))
            stage = registration["registered"][0]["stage"]
            self.assertEqual(registration["preparation"]["/output/test.zip"]["status"], "prepared")
            self.assertTrue((Path(td)/stage.lstrip("/")/"nested").is_dir())
            self.assertFalse(any(p.is_file() for p in Path(td).rglob("*")))
            await a.run_tool("write_file", {"path":stage+"/summary.csv","content":"x,y\n2,4\n"})
            self.assertTrue((Path(td)/"output/test.zip").exists())
            self.assertEqual((await a.verify_deliverables())[0]["status"], "fail")
            a.messages.extend([{"role":"assistant", "content":"abc"*6000} for _ in range(6)])
            self.assertTrue(await a.compact(force=True))
            self.assertIn(stage + "/summary.csv", a.memory_message["content"])
            await a.run_tool("write_file", {"path":stage+"/nested/report.txt","content":"For x=2, x squared is 4."})
            self.assertEqual((await a.verify_deliverables())[0]["status"], "pass")
            with zipfile.ZipFile(Path(td)/"output/test.zip") as z:
                self.assertEqual(z.read("summary.csv"), b"x,y\n2,4\n".replace(b"\n",os.linesep.encode()))
                self.assertEqual(z.read("nested/report.txt"), b"For x=2, x squared is 4.")
