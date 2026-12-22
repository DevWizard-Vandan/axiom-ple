"""Bounded, read-only inspection of an explicitly named project input.

Runs inside the task container. No network, directory walks, or evaluator access.
The agent selects subsequent pages/sheets/rows based on the returned evidence.
"""
import collections
import csv
import json
import itertools
import pathlib
import subprocess
import sys
import zipfile


def _dxf_entity(entity, local=False):
    """Extract a bounded set of DXF attributes without inferring design intent."""
    from ezdxf import bbox

    def value(v):
        if isinstance(v, (str, int, float, bool)) or v is None:
            return v[:400] if isinstance(v, str) else v
        try:
            return [float(x) for x in v]
        except (TypeError, ValueError):
            return str(v)[:200]

    kind = entity.dxftype()
    row = {"type": kind, "handle": entity.dxf.get("handle"), "layer": entity.dxf.get("layer", "0")}
    fields = {
        "LINE": ("start", "end"), "POINT": ("location",),
        "CIRCLE": ("center", "radius"), "ARC": ("center", "radius", "start_angle", "end_angle"),
        "ELLIPSE": ("center", "major_axis", "ratio", "start_param", "end_param"),
        "TEXT": ("text", "insert", "align_point", "height", "rotation"),
        "MTEXT": ("insert", "char_height", "rotation", "width"),
        "ATTRIB": ("tag", "text", "insert", "height", "rotation"),
        "ATTDEF": ("tag", "text", "insert", "height", "rotation"),
        "LWPOLYLINE": ("elevation",), "POLYLINE": ("elevation",),
        "INSERT": ("name", "insert", "xscale", "yscale", "zscale", "rotation", "row_count", "column_count", "row_spacing", "column_spacing"),
        "DIMENSION": ("text", "defpoint", "defpoint2", "defpoint3", "defpoint4", "dimtype", "actual_measurement"),
        "SOLID": ("vtx0", "vtx1", "vtx2", "vtx3"),
        "TRACE": ("vtx0", "vtx1", "vtx2", "vtx3"),
        "3DFACE": ("vtx0", "vtx1", "vtx2", "vtx3"),
    }.get(kind, ())
    for field in fields:
        if entity.dxf.is_supported(field):
            item = entity.dxf.get(field, None)
            if item is not None:
                row[field] = value(item)
    if entity.dxf.is_supported("extrusion"):
        row["extrusion"] = value(entity.dxf.get("extrusion", (0, 0, 1)))
    if kind == "MTEXT":
        row["text"] = entity.plain_text()[:400]
    if kind == "LWPOLYLINE":
        row["closed"] = bool(entity.closed)
        row["vertex_count"] = len(entity)
        row["vertices_xy_startwidth_endwidth_bulge"] = [
            [float(v) for v in point] for point in itertools.islice(iter(entity), 24)]
        row["vertices_truncated"] = len(entity) > 24
    elif kind == "POLYLINE":
        row["closed"] = bool(entity.is_closed)
        row["vertex_count"] = len(entity.vertices)
        row["vertices_xyz"] = [value(v.dxf.location) for v in entity.vertices[:24]]
        row["vertices_truncated"] = len(entity.vertices) > 24
    elif kind == "INSERT":
        row["attributes"] = [{"tag": a.dxf.tag, "text": a.dxf.text[:400]}
                             for a in entity.attribs[:12]]
    elif kind == "DIMENSION":
        # Keep the displayed text and computed geometry separate.
        try:
            row["geometry_measurement"] = value(entity.get_measurement())
        except (ValueError, TypeError, AttributeError, ZeroDivisionError, NotImplementedError):
            pass
    try:
        ext = bbox.extents([entity], fast=True)
        if ext.has_data:
            row["bbox_approx"] = [value(ext.extmin), value(ext.extmax)]
    except Exception as exc:
        row["bbox_unavailable"] = type(exc).__name__
    row["coordinate_note"] = "block-local geometry" if local else "raw DXF attributes; OCS may differ from WCS"
    return row


def _inspect_dxf(p, out, selector, start, count):
    import ezdxf
    doc = ezdxf.readfile(str(p))
    model = doc.modelspace()
    out["insertion_units"] = doc.header.get("$INSUNITS", 0)
    out["dxf_version"] = doc.dxfversion
    out["note"] = ("Raw drawing coordinates/units, not interpreted engineering dimensions. "
                   "Entity attributes may be OCS; approximate bounding boxes are in the layout's coordinate frame. "
                   "Block-local rows need INSERT transforms; text/dimensions require context. "
                   "No inferred connectivity, loads, or unit conversion.")
    if not selector or selector == "layers":
        layer_summary = collections.defaultdict(collections.Counter)
        for e in model:
            layer_summary[e.dxf.get("layer", "0")][e.dxftype()] += 1
        layers = sorted(layer_summary.items(), key=lambda item: (-sum(item[1].values()), item[0]))
        out["entities"] = dict(collections.Counter(e.dxftype() for e in model))
        out["layer_count"] = len(layers)
        out["layer_summary"] = [{"layer": name, "count": sum(types.values()), "types": dict(types)}
                                for name, types in layers[start-1:start-1+count]]
        if len(layers) > start-1+count:
            out["next_start"] = start+count
        out["layouts"] = list(doc.layout_names())[:40]
        out["blocks"] = [block.name for block in itertools.islice(doc.blocks, 60)]
        out["selectors"] = ["layers", "labels", "layer:<exact layer>", "type:<DXF type>", "block:<exact name>", "layout:<exact name>", "all"]
        return out
    local = False
    if selector.startswith("block:"):
        scope = doc.blocks.get(selector[6:])
        if scope is None:
            raise ValueError("unknown block name")
        local = True
        entities = iter(scope)
    elif selector.startswith("layout:"):
        scope = doc.layouts.get(selector[7:])
        entities = iter(scope)
    elif selector.startswith("layer:"):
        layer = selector[6:].casefold()
        entities = (e for e in model if e.dxf.get("layer", "0").casefold() == layer)
    elif selector.startswith("type:"):
        kind = selector[5:].upper()
        entities = (e for e in model if e.dxftype() == kind)
    elif selector == "labels":
        entities = (e for e in model if e.dxftype() in {"TEXT", "MTEXT", "ATTRIB", "ATTDEF", "DIMENSION"})
    elif selector == "all":
        entities = iter(model)
    else:
        raise ValueError("unknown DXF selector; inspect without selector for options")
    out["selector"] = selector
    out["rows"] = []
    chars = 0
    for i, entity in enumerate(itertools.islice(entities, start-1, start-1+count+1), start):
        if len(out["rows"]) == count:
            out["next_start"] = i
            break
        try:
            row = _dxf_entity(entity, local)
        except Exception as exc:
            row = {"type": entity.dxftype(), "handle": entity.dxf.get("handle"), "inspection_error": type(exc).__name__}
        row["index"] = i
        n = len(json.dumps(row, ensure_ascii=False, default=str))
        if out["rows"] and chars + n > 8500:
            out["next_start"] = i
            break
        chars += n
        out["rows"].append(row)
    return out


def inspect_source(path, selector="", start=1, count=8):
    p = pathlib.Path(path)
    start, count = max(1, int(start)), max(1, min(40, int(count)))
    if not p.is_file():
        return {"error": "not a regular file", "path": str(p)}
    out = {"path": str(p), "bytes": p.stat().st_size, "format": p.suffix.lower()}
    ext = out["format"]
    if ext == ".pdf":
        count = min(count, 8)
        try:
            import fitz
            with fitz.open(str(p)) as doc:
                out["page_count"] = len(doc)
                out["pages"] = [{"page": n + 1, "text": doc[n].get_text()[:12000]}
                                for n in range(start - 1, min(len(doc), start - 1 + count))]
        except ImportError:
            result = subprocess.run(["pdftotext", "-f", str(start), "-l", str(start + count - 1), "-layout", str(p), "-"], capture_output=True, text=True, timeout=50, check=True)
            out["text"] = result.stdout[:45000]
            out["pages_requested"] = [start, start + count - 1]
        out["note"] = "Text extraction only. Check drawing geometry or scanned pages with a renderer."
    elif ext in {".xlsx", ".xlsm"}:
        import openpyxl
        book = openpyxl.load_workbook(str(p), read_only=True, data_only=False)
        try:
            out["sheets"] = [{"name": w.title, "rows": w.max_row, "columns": w.max_column} for w in book.worksheets[:100]]
            if selector:
                w = book[selector]
                out["sheet"] = selector
                out["rows"] = [{"row": i, "cells_A_to_T": [str(v)[:500] if v is not None else None for v in row]}
                               for i, row in enumerate(w.iter_rows(min_row=start, max_row=start + count - 1, max_col=min(w.max_column or 20, 20), values_only=True), start)]
                out["note"] = "Formulas are shown literally; use explicit calculation and source references."
        finally:
            book.close()
    elif ext in {".csv", ".tsv"}:
        with p.open(encoding="utf-8-sig", errors="replace", newline="") as f:
            reader = csv.reader(f, delimiter="\t" if ext == ".tsv" else ",")
            out["rows"] = []
            for i, row in enumerate(reader, 1):
                if i >= start + count:
                    break
                if i == 1:
                    out["header"] = row[:50]
                if i >= start:
                    out["rows"].append({"row": i, "values": [v[:500] for v in row[:50]]})
    elif ext in {".zip", ".docx", ".pptx", ".odt"}:
        with zipfile.ZipFile(p) as z:
            out["members"] = [{"name": i.filename, "bytes": i.file_size} for i in z.infolist()[start - 1:start - 1 + count]]
            out["member_count"] = len(z.infolist())
    elif ext == ".dxf":
        return _inspect_dxf(p, out, selector, start, count)
    elif ext == ".ifc":
        import ifcopenshell
        doc = ifcopenshell.open(str(p))
        out["schema"] = doc.schema
        out["products"] = dict(collections.Counter(e.is_a() for e in doc.by_type("IfcProduct")))
        out["note"] = "Object counts only; inspect placements, units, properties and geometry separately."
    elif ext in {".txt", ".md", ".json", ".xml", ".yaml", ".yml", ".py", ".log", ".ini", ".cfg"}:
        with p.open(encoding="utf-8-sig", errors="replace") as f:
            out["lines"] = [{"line": i, "text": line.rstrip()[:2500]} for i, line in enumerate(itertools.islice(f, start - 1, start - 1 + count), start)]
    else:
        out["note"] = "Unsupported structured format; use relevant task-provided parser or targeted shell commands."
    return out


if __name__ == "__main__":
    try:
        print(json.dumps(inspect_source(**json.loads(sys.argv[1])), ensure_ascii=False, default=str))
    except Exception as exc:
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"[:400]}))
