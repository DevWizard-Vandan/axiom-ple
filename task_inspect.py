"""This source runs *inside* the task container, on an explicit deliverable.

It performs bounded structural checks, not a design or safety certification.
"""
import csv
import json
import pathlib
import re
import sys
import zipfile


def inspect(path):
    p = pathlib.Path(path)
    if not p.is_file():
        return {"status": "fail", "reason": "not a regular file"}
    size = p.stat().st_size
    ext = p.suffix.lower()
    result = {"status": "pass" if size else "fail", "bytes": size, "format": ext,
              "scope": "format/structure only; not engineering correctness"}
    if not size:
        return result
    with p.open("rb") as f:
        head = f.read(4096)
        f.seek(max(0, size - 4096))
        tail = f.read()
    try:
        if ext in {".docx", ".xlsx", ".pptx", ".odt", ".ods", ".zip"}:
            required = {".docx": "word/document.xml", ".xlsx": "xl/workbook.xml",
                        ".pptx": "ppt/presentation.xml", ".odt": "content.xml", ".ods": "content.xml"}
            with zipfile.ZipFile(p) as z:
                names = set(z.namelist())
                result["members"] = len(names)
                if ext in required and required[ext] not in names:
                    raise ValueError("required package member missing: " + required[ext])
                if ext in {".docx", ".xlsx", ".pptx"} and "[Content_Types].xml" not in names:
                    raise ValueError("OOXML content types missing")
                if sum(i.file_size for i in z.infolist()) <= 64 * 1024 * 1024 and len(names) <= 10_000:
                    corrupt = z.testzip()
                    if corrupt:
                        raise ValueError("package CRC error")
                    result["crc_checked"] = True
                else:
                    result["crc_checked"] = False
                if ext == ".xlsx":
                    result["sheet_xml_count"] = sum(bool(re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)) for n in names)
                    result["sheet_count_check"] = "verify expected sheets/formulas with a spreadsheet library"
                elif ext == ".pptx":
                    result["slide_xml_count"] = sum(bool(re.fullmatch(r"ppt/slides/slide\d+\.xml", n)) for n in names)
        elif ext == ".pdf":
            if b"%PDF-" not in head[:1024] or b"%%EOF" not in tail:
                raise ValueError("missing PDF header or EOF marker")
            try:
                import fitz
                with fitz.open(str(p)) as doc:
                    result["pages"] = len(doc)
                    if not len(doc):
                        raise ValueError("PDF has no pages")
            except ImportError:
                result["note"] = "header/EOF only; use available PDF parser for full page check"
        elif ext == ".ifc":
            if b"ISO-10303-21;" not in head or b"END-ISO-10303-21;" not in tail:
                raise ValueError("invalid or incomplete IFC STEP envelope")
            try:
                import ifcopenshell
                if size > 64 * 1024 * 1024:
                    result["note"] = "large IFC: envelope only; run explicit geometry checks separately"
                else:
                    model = ifcopenshell.open(str(p))
                    result["schema"] = model.schema
                    result["projects"] = len(model.by_type("IfcProject"))
                    result["products"] = len(model.by_type("IfcProduct"))
            except ImportError:
                result["note"] = "envelope only; IFC parser unavailable"
        elif ext == ".json" and size <= 8 * 1024 * 1024:
            with p.open(encoding="utf-8-sig") as f:
                obj = json.load(f)
            result["root_type"] = type(obj).__name__
        elif ext in {".csv", ".tsv"}:
            with p.open(encoding="utf-8-sig", newline="") as f:
                rows = csv.reader(f, delimiter="\t" if ext == ".tsv" else ",")
                widths = []
                for i, row in enumerate(rows):
                    if i >= 200:
                        break
                    widths.append(len(row))
            result["rows_sampled"] = len(widths)
            result["consistent_sample_width"] = len(set(widths)) <= 1
        elif ext == ".png" and not head.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("PNG signature missing")
        elif ext in {".jpg", ".jpeg"} and not (head.startswith(b"\xff\xd8") and b"\xff\xd9" in tail):
            raise ValueError("JPEG markers missing")
        else:
            result["note"] = "nonempty file; format may require a domain parser"
    except Exception as exc:
        result.update(status="fail", reason=f"{type(exc).__name__}: {exc}"[:300])
    return result


if __name__ == "__main__":
    print(json.dumps(inspect(sys.argv[1])))
