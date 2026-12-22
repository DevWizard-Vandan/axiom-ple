"""Check only explicitly declared deliverables; never read a grader or answer key."""
import json
import pathlib
import sys
import zipfile


def check_contract(items):
    results = []
    for item in items:
        p = pathlib.Path(item["path"])
        row = {"path": str(p), "status": "fail"}
        try:
            if not p.is_file() or not p.stat().st_size:
                raise ValueError("missing or empty requested file")
            row["bytes"] = p.stat().st_size
            members = item.get("members") or []
            if members or p.suffix.lower() == ".zip":
                with zipfile.ZipFile(p) as archive:
                    entries = {i.filename: i for i in archive.infolist() if not i.is_dir()}
                    missing = [m for m in members if m not in entries or entries[m].file_size <= 0]
                    row["missing_or_empty_members"] = missing
                    if missing:
                        raise ValueError("required archive members absent or empty")
                    if not entries:
                        raise ValueError("archive contains no files")
            row["status"] = "pass"
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            row["reason"] = str(exc)[:200]
        row["scope"] = "existence / archive structure only, not correctness"
        results.append(row)
    return results


if __name__ == "__main__":
    print(json.dumps(check_contract(json.loads(sys.argv[1])), ensure_ascii=False))
