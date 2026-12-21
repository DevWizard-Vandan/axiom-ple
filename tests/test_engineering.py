import json
import pathlib
import tempfile
import unittest
import zipfile

from engineering import Ledger, quantity_check
from task_inspect import inspect


def check(actual, actual_unit, reference, reference_unit, relation="eq", tolerance=0):
    return quantity_check([dict(label="synthetic", actual=actual, actual_unit=actual_unit,
                                reference=reference, reference_unit=reference_unit,
                                relation=relation, tolerance=tolerance)])[0]


class EngineeringTests(unittest.TestCase):
    def test_force_conversion(self):
        self.assertEqual(check(12, "kN", 12000, "N")["status"], "pass")

    def test_pressure_conversion(self):
        self.assertEqual(check(3.2, "MPa", 3200, "kPa")["status"], "pass")

    def test_flow_conversion(self):
        self.assertEqual(check(60, "liter/minute", 1, "liter/second")["status"], "pass")

    def test_temperature_conversion(self):
        self.assertEqual(check(32, "degF", 0, "degC", tolerance=1e-8)["status"], "pass")

    def test_units_incompatible(self):
        self.assertEqual(check(1, "kN", 1, "meter")["status"], "error")

    def test_unknown_unit(self):
        self.assertEqual(check(1, "nonsenseunit", 1, "meter")["status"], "error")

    def test_strict_upper_limit(self):
        self.assertEqual(check(101, "kPa", 100, "kPa", "le")["status"], "fail")
        self.assertEqual(check(99, "kPa", 100, "kPa", "le")["margin"], 1)

    def test_strict_lower_limit(self):
        self.assertEqual(check(9, "mm", 10, "mm", "ge")["status"], "fail")
        self.assertEqual(check(10, "mm", 10, "mm", "ge")["status"], "pass")

    def test_explicit_tolerance(self):
        self.assertEqual(check(100.1, "mm", 100, "mm", tolerance=.2)["status"], "pass")
        self.assertEqual(check(100.3, "mm", 100, "mm", tolerance=.2)["status"], "fail")

    def test_invalid_numbers(self):
        for val in (float("nan"), float("inf"), True, "3"):
            self.assertEqual(check(val, "m", 1, "m")["status"], "error")

    def test_negative_tolerance(self):
        self.assertEqual(check(1, "m", 1, "m", tolerance=-1)["status"], "error")

    def test_unit_syntax(self):
        self.assertEqual(check(1, "N; import os", 1, "N")["status"], "error")

    def test_ledger_update(self):
        book = Ledger()
        book.record([{"id": "a", "status": "open", "claim": "synthetic"}])
        book.record([{"id": "a", "status": "checked", "evidence": "test note"}])
        self.assertEqual(len(book.entries), 1)
        self.assertFalse(book.unresolved())

    def test_ledger_checked_requires_evidence(self):
        book = Ledger()
        with self.assertRaises(ValueError):
            book.record([{"id": "1", "status": "checked"}])
        self.assertFalse(book.entries)

    def test_ledger_atomic_bound(self):
        book = Ledger(limit=1)
        with self.assertRaises(ValueError):
            book.record([{"id": "a"}, {"id": "b"}])
        self.assertFalse(book.entries)

    def test_ledger_unresolved_first(self):
        book = Ledger()
        book.record([{"id": "a", "status": "checked", "evidence": "source"}, {"id": "b", "status": "failed"}])
        self.assertEqual(book.snapshot()[0]["id"], "b")


class ArtifactTests(unittest.TestCase):
    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(inspect(pathlib.Path(tmp)/"missing.pdf")["status"], "fail")

    def test_invalid_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)/"broken.pdf"; p.write_text("not a pdf")
            self.assertEqual(inspect(p)["status"], "fail")

    def test_empty_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)/"empty.txt"; p.touch()
            self.assertEqual(inspect(p)["status"], "fail")

    def test_json_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)/"result.json"; p.write_text(json.dumps({"synthetic": 1}))
            self.assertEqual(inspect(p)["status"], "pass")
            p.write_text("{")
            self.assertEqual(inspect(p)["status"], "fail")

    def test_corrupt_xlsx(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)/"output.xlsx"
            with zipfile.ZipFile(p, "w") as z: z.writestr("not-a-workbook.txt", "sample")
            self.assertEqual(inspect(p)["status"], "fail")

    def test_zip_crc_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)/"output.zip"
            with zipfile.ZipFile(p, "w") as z: z.writestr("report.txt", "synthetic")
            self.assertTrue(inspect(p)["crc_checked"])

    def test_csv_inconsistent_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)/"output.csv"; p.write_text("a,b\n1,2\n3\n")
            self.assertFalse(inspect(p)["consistent_sample_width"])

    def test_ifc_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp)/"output.ifc"; p.write_text("ISO-10303-21;\nHEADER;")
            self.assertEqual(inspect(p)["status"], "fail")
