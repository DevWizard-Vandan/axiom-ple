"""Offline inspection of a completed local run. No network or task execution."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import zipfile
import zlib
import io
from pathlib import PurePosixPath


def package_error(reason):
    """Only emit fixed categories. Never return snippets of code or task data."""
    reason = str(reason)
    if "timed out" in reason or "TimeoutExpired" in reason:
        return "timeout"
    if "Generator must save" in reason:
        return "missing or empty generator output"
    if reason.startswith("Generator failed"):
        for name in ("ModuleNotFoundError", "ImportError", "FileNotFoundError", "PermissionError",
                     "AttributeError", "KeyError", "NameError", "IndexError", "ValueError",
                     "SyntaxError", "TypeError", "ZeroDivisionError", "AssertionError", "OSError"):
            if name + ":" in reason:
                return "generator " + name
        return "generator process failed"
    if "read-back verification" in reason:
        return "ZIP verification failed"
    if "output changed" in reason:
        return "destination changed"
    return "unclassified helper error"


def inspect_export(path, registered=None):
    """Inspect generated files only, without extracting or executing them."""
    if not path.is_file():
        return {"status": "absent at expected export path"}
    report = {"bytes": path.stat().st_size}
    try:
        with zipfile.ZipFile(path) as z:
            files = [i for i in z.infolist() if not i.is_dir()]
            names = {i.filename for i in files}
            report.update(count=len(files), duplicates=len(files)-len(names),
                          empty=sum(i.file_size == 0 for i in files),
                          unsafe_paths=sum(n.startswith("/") or ".." in PurePosixPath(n).parts
                                           or "\\" in n or ":" in n for n in names))
            if registered:
                report.update(registered_count=len(registered),
                              missing_registered=len(registered - names),
                              unregistered=len(names - registered))
                report["missing_types"] = dict(Counter(
                    ext if ext in {".xlsx",".docx",".pdf",".csv",".md",".txt",".json",".dxf",".ifc",".py",".png",".zip"} else "other"
                    for ext in (PurePosixPath(m).suffix.lower() for m in registered - names)))
            if len(files) > 200 or sum(i.file_size for i in files) > 128 * 1024**2:
                return dict(report, status="inspection size limit")
            report["members"] = []
            for info in files:
                ext = PurePosixPath(info.filename).suffix.lower()
                data = z.read(info)
                row = {"type": ext if ext in {".csv",".json",".txt",".md",".pdf",".xlsx",".docx",".dxf",".ifc",".py",".png",".zip"} else "other",
                       "bytes": len(data), "depth": info.filename.count("/")}
                if ext == ".pdf":
                    row["pdf_header"] = data.startswith(b"%PDF-")
                elif ext in (".xlsx", ".docx"):
                    try:
                        with zipfile.ZipFile(io.BytesIO(data)) as doc:
                            main = "xl/workbook.xml" if ext == ".xlsx" else "word/document.xml"
                            row["office_main_part"] = main in doc.namelist()
                            if ext == ".xlsx":
                                row["sheet_parts"] = sum(bool(re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)) for n in doc.namelist())
                    except zipfile.BadZipFile:
                        row["office_main_part"] = False
                elif ext == ".dxf":
                    row["dxf_eof"] = data.rstrip().endswith(b"EOF")
                elif ext in (".csv", ".txt", ".md", ".py"):
                    row["lines"] = data.count(b"\n") + int(bool(data) and not data.endswith(b"\n"))
                report["members"].append(row)
            report["status"] = "CRC checked" if files else "empty archive"
    except (OSError, RuntimeError, zipfile.BadZipFile, zlib.error, EOFError, ValueError) as exc:
        report["status"] = type(exc).__name__
    return report


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def summarize(trial, expected, export=None):
    agent = trial / "agent"
    capture = read(trial / "deliverables" / "capture.json")
    trajectory = read(agent / "trajectory.json")
    report = {"capture_available": bool(capture), "trajectory_available": bool(trajectory)}
    if capture:
        report.update(captured_count=len(capture.get("files", {})),
                      expected_captured=expected.lstrip("/") in capture.get("files", {}),
                      capture_error=bool(capture.get("error")),
                      skipped_count=len(capture.get("skipped", [])),
                      deleted_count=len(capture.get("deleted", [])))
    events = []
    for log in sorted(agent.glob("axiom-*.txt")):
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.startswith("harness: axiom:"):
                continue
            action = re.fullmatch(r"harness: axiom: delivery (build_member|repair_member|set_deliverables|record_evidence|other) (failed|returned|invalid_args|member_mismatch|missing_code)", line)
            if action:
                events.append(" ".join(action.groups()))
            if line.startswith("harness: axiom: turn="):
                report["last_turn"] = {k: int(v) for k, v in re.findall(
                    r"\b(turn|calls|registered|failures)=(\d{1,9})\b", line)}
            for pattern, label in [
                ("local credit guard", "cost guard"), ("local request quota", "request guard"),
                ("two local call deadlines", "call watchdog"), ("budget stop", "budget stop"),
                ("three consecutive length", "repeated truncation"), ("provider or deadline stop", "provider/deadline"),
                ("model final", "model final"), ("read-only cycle", "read-only cycle"),
                ("incomplete-deliverable recovery", "missing-file recovery"),
                ("rolling context", "compaction"), ("truncation recovery", "truncation recovery")]:
                if pattern in line:
                    events.append(label)
    report["harness_events"] = dict(Counter(events))
    report["last_events"] = events[-6:]
    checks, errors, writes, mentions, packages = [], Counter(), [], [], []
    checkpoints, stage_refs, stage_writes = Counter(), [], []
    helper_calls = 0
    registered = None
    for step in trajectory.get("steps", []):
        if step.get("source") != "agent":
            continue
        sid = step.get("step_id")
        vals = (step.get("observation") or {}).get("results", [])
        for call in step.get("tool_calls") or []:
            args = call.get("arguments") or {}
            if not isinstance(args, dict):
                continue
            cmd = str(args.get("command", ""))
            path = str(args.get("path", ""))
            helper = "def checkpoint(target, stage, members" in cmd or "Build a ZIP from exactly the requested staged files" in cmd
            if helper:
                helper_calls += 1
            elif "def check_contract(items)" not in cmd and ("/tmp/axiom-stage-" in cmd or "/tmp/axiom-stage-" in path):
                stage_refs.append(sid)
            if call.get("function_name") in ("write_file", "edit_file"):
                writes.append(sid)
                if path.startswith("/tmp/axiom-stage-"):
                    stage_writes.append(sid)
            if not helper and "def check_contract(items)" not in cmd and (Path(expected).name in cmd or Path(expected).name in path):
                mentions.append(sid)
            if not helper and "def check_contract(items)" not in cmd and "def inspect_source(" not in cmd and "def inspect(path)" not in cmd and re.search(r"\b(?:ZipFile|make_archive|zip\s+-|zip\s+\S+\.zip)", cmd):
                packages.append(sid)
            for obs in vals:
                if obs.get("source_call_id") and obs["source_call_id"] != call.get("tool_call_id"):
                    continue
                value = str(obs.get("content") or "")
                exit_code = re.search(r"(?i)^\s*exit[ _]code[ :=]+(-?\d+)", value)
                if exit_code and int(exit_code[1]) != 0:
                    kinds = re.findall(r"(?m)^\s*(?:\w+\.)*([A-Za-z_]\w*(?:Error|Exception))\s*:", value)
                    errors[kinds[-1] if kinds else "nonzero exit"] += 1
                # Identify the harness's own contract checker, never execute recorded code.
                if helper:
                    try:
                        data, _ = json.JSONDecoder().raw_decode(value[value.index("{"):])
                        state = data.get("status")
                        if state not in ("prepared", "waiting", "partial", "complete", "external", "preserved", "error"):
                            raise ValueError
                        summary = {"step": sid, "status": state}
                        if state == "error":
                            summary["category"] = package_error(data.get("reason"))
                            report.setdefault("zip_errors", []).append(summary)
                        if state in ("waiting", "partial", "complete") and isinstance(data.get("missing"), list):
                            members = data.get("packed", []) + data["missing"]
                            if members and all(isinstance(m, str) for m in members):
                                registered = set(members)
                        for key in ("packed", "missing"):
                            if isinstance(data.get(key), list):
                                summary[key] = len(data[key])
                        report["last_zip_result"] = summary
                        checkpoints[state] += 1
                    except (ValueError, AttributeError, TypeError):
                        checkpoints["unreadable"] += 1
                    continue
                if "def check_contract(items)" not in cmd:
                    continue
                start = value.find('[{')
                if start < 0:
                    checks.append([sid, "unreadable"])
                    continue
                try:
                    rows, _ = json.JSONDecoder().raw_decode(value[start:])
                    for row in rows:
                        status = "pass" if row.get("status") == "pass" else "unknown"
                        if row.get("status") == "fail":
                            status = "file absent/empty" if not row.get("bytes") else "archive check failed"
                        checks.append([sid, "exact path" if row.get("path") == expected else "different path", status])
                except (ValueError, TypeError, AttributeError):
                    checks.append([sid, "unreadable"])
    if export is not None and expected.lower().endswith(".zip"):
        report["run_export"] = inspect_export(export, registered)
    report.update(zip_helper_calls=helper_calls, zip_status_counts=dict(checkpoints),
                  stage_reference_steps=stage_refs[-12:], stage_write_steps=stage_writes[-12:],
                  contract_checks=checks[-16:], direct_write_steps=writes[-12:],
                  filename_mentions=mentions[-12:], possible_packaging_steps=packages[-12:],
                  failed_commands=dict(errors.most_common(12)))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("task")
    args = parser.parse_args()
    import yaml
    run = args.run.resolve()
    kit = run.parent.parent
    tasks = yaml.safe_load((kit / "eval" / "dev_set.yaml").read_text(encoding="utf-8"))["tasks"]
    task = next(t for t in tasks if t["id"] == args.task)
    paths = task["deliverables"]
    if len(paths) != 1:
        raise SystemExit("This check covers tasks with one declared deliverable.")
    print("Expected file from local public manifest:", paths[0])
    trials = sorted(run.glob("attempt*/jobs/*/" + task["id"] + "__*/agent"))
    if not trials:
        raise SystemExit("No matching agent directory in this run.")
    for agent in trials:
        print(agent.parent.name)
        export = run / "artifacts" / task["id"] / "files" / paths[0].lstrip("/")
        print(json.dumps(summarize(agent.parent, paths[0], export), indent=2))
    print("Mentions and command patterns are hints only. Capture confirms collection.")


if __name__ == "__main__":
    main()
