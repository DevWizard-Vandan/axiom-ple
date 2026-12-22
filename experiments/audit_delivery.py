"""Offline inspection of a completed local run. No network or task execution."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def summarize(trial, expected):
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
            action = re.fullmatch(r"harness: axiom: delivery (build_member|set_deliverables|record_evidence|other) (failed|returned|invalid_args|member_mismatch|missing_code)", line)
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
        print(json.dumps(summarize(agent.parent, paths[0]), indent=2))
    print("Mentions and command patterns are hints only. Capture confirms collection.")


if __name__ == "__main__":
    main()
