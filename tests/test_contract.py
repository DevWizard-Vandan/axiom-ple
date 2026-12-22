import pathlib
import importlib.util
import tempfile
import unittest
import zipfile

from task_contract import check_contract
from task_source import inspect_source


class ContractTests(unittest.TestCase):
    def test_archive_member_missing_and_present(self):
        with tempfile.TemporaryDirectory() as root:
            p = pathlib.Path(root) / 'submission.zip'
            with zipfile.ZipFile(p, 'w') as z:
                z.writestr('calc.csv', 'load,unit\n3,kN\n')
                z.writestr('empty.txt', '')
            self.assertEqual(check_contract([{'path':str(p),'members':['calc.csv']}])[0]['status'], 'pass')
            self.assertEqual(check_contract([{'path':str(p),'members':['empty.txt','missing.md']}])[0]['missing_or_empty_members'], ['empty.txt','missing.md'])

    def test_source_selects_csv_rows(self):
        with tempfile.TemporaryDirectory() as root:
            p = pathlib.Path(root) / 'inputs.csv'
            p.write_text('load,unit\n3,kN\n4,kN\n5,kN\n')
            result = inspect_source(str(p), start=3, count=1)
            self.assertEqual(result['header'], ['load','unit'])
            self.assertEqual(result['rows'], [{'row':3,'values':['4','kN']}])

    def test_source_selects_text_lines(self):
        with tempfile.TemporaryDirectory() as root:
            p = pathlib.Path(root) / 'brief.md'
            p.write_text('first\nsecond\nthird\n')
            self.assertEqual(inspect_source(str(p), start=2, count=1)['lines'], [{'line':2,'text':'second'}])


@unittest.skipUnless(importlib.util.find_spec("ezdxf"), "optional CAD test parser not installed")
class DxfSourceTests(unittest.TestCase):
    def setUp(self):
        import ezdxf
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = pathlib.Path(self.tmp.name) / "synthetic.dxf"
        doc = ezdxf.new("R2010")
        doc.header["$INSUNITS"] = 4
        doc.layers.new("FRAME")
        doc.layers.new("NOTES")
        model = doc.modelspace()
        model.add_line((1, 2), (9, 4), dxfattribs={"layer": "FRAME"})
        model.add_lwpolyline([(1, 2), (3, 4), (5, 6)], close=True, dxfattribs={"layer": "FRAME"})
        model.add_polyline3d([(1, 2, 3), (4, 5, 6)], dxfattribs={"layer": "FRAME"})
        model.add_text("Example label", dxfattribs={"layer": "NOTES", "insert": (2, 3)})
        block = doc.blocks.new("SYNTH_BLOCK")
        block.add_line((0, 0), (2, 0))
        model.add_blockref("SYNTH_BLOCK", (100, 200))
        doc.saveas(self.path)

    def test_dxf_inventory_and_paginated_layer_geometry(self):
        summary = inspect_source(str(self.path))
        self.assertEqual(summary["insertion_units"], 4)
        self.assertEqual(summary["layer_summary"][0]["layer"], "FRAME")
        result = inspect_source(str(self.path), "layer:FRAME", count=1)
        self.assertEqual(result["rows"][0]["start"], [1.0, 2.0, 0.0])
        self.assertEqual(result["rows"][0]["end"], [9.0, 4.0, 0.0])
        self.assertEqual(result["next_start"], 2)
        poly = inspect_source(str(self.path), "layer:FRAME", start=2, count=2)["rows"]
        self.assertTrue(poly[0]["closed"])
        self.assertEqual(poly[0]["vertex_count"], 3)
        self.assertEqual(poly[1]["vertices_xyz"], [[1.,2.,3.],[4.,5.,6.]])

    def test_dxf_labels_and_block_local_coordinates(self):
        label = inspect_source(str(self.path), "labels")["rows"][0]
        self.assertEqual(label["text"], "Example label")
        insertion = inspect_source(str(self.path), "type:INSERT")["rows"][0]
        self.assertEqual(insertion["insert"], [100.,200.,0.])
        block = inspect_source(str(self.path), "block:SYNTH_BLOCK")["rows"][0]
        self.assertEqual(block["end"], [2.,0.,0.])
        self.assertIn("block-local", block["coordinate_note"])
