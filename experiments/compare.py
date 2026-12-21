"""Create Stage 1 figures from actual official eval/run.py results, never estimates.

Run outside the evaluation container. Do not commit raw task contents or secrets.
Install matplotlib locally for this report script (not a runtime dependency).
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import math
from pathlib import Path
import statistics


def load_run(path):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = d.get("tasks")
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{path}: no measured task records")
    ids = [r["id"] for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path}: duplicate task IDs")
    for r in rows:
        if not isinstance(r.get("measured"), bool) or not isinstance(r.get("score"), (int, float)) or not 0 <= r["score"] <= 1:
            raise ValueError(f"{path}: invalid task record")
    return d


def summarize(d):
    rows = d["tasks"]
    seconds = [r["seconds"] for r in rows if isinstance(r.get("seconds"), (int, float)) and math.isfinite(r["seconds"]) and r["seconds"] >= 0]
    return {"model": d.get("model", "unknown"), "judge": d.get("judge_model", "unknown"),
            "tasks": len(rows), "measured": sum(r["measured"] for r in rows),
            "mean_score": sum(r["score"] if r["measured"] else 0 for r in rows) / len(rows),
            "runtime_coverage": len(seconds), "mean_runtime_seconds": statistics.mean(seconds) if seconds else None}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", action="append", required=True, help="Label=path/to/official/results.json")
    p.add_argument("--final", required=True, help="Label of run used for failure chart")
    p.add_argument("--labels", type=Path, help="Optional CSV: task_id,cause,evidence (manual review of real failures)")
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    runs = {}
    for s in a.run:
        label, path = s.split("=", 1)
        if label in runs:
            p.error("duplicate label")
        runs[label] = load_run(path)
    if a.final not in runs:
        p.error("--final must match a --run label")
    task_sets = {frozenset(r["id"] for r in d["tasks"]) for d in runs.values()}
    if len(task_sets) != 1:
        p.error("runs must contain the same task IDs for a fair comparison")
    judges = {d.get("judge_model") for d in runs.values()}
    if len(judges) != 1:
        p.error("use the same judge across comparisons")
    summaries = {label: summarize(d) for label, d in runs.items()}
    if any(s["runtime_coverage"] != s["tasks"] or s["measured"] != s["tasks"] for s in summaries.values()):
        p.error("incomplete measurement/runtime coverage: do not plot a misleading Pareto comparison")
    labels = {}
    if a.labels:
        with a.labels.open(newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if row.get("task_id") and row.get("cause") and row.get("evidence"):
                    labels[row["task_id"]] = row["cause"]
    failures = collections.Counter()
    for r in runs[a.final]["tasks"]:
        if not r["measured"]:
            failures["Unmeasured"] += 1
        elif r["score"] < 1:
            failures[labels.get(r["id"], "Not yet classified")] += 1
        else:
            failures["Full score"] += 1
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out/"comparison.json").write_text(json.dumps(summaries, indent=2), encoding="utf-8")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 12, "axes.spines.top": False, "axes.spines.right": False})
    fig, ax = plt.subplots(figsize=(9, 5.2), layout="constrained")
    for label, s in summaries.items():
        x, y = s["mean_runtime_seconds"]/60, s["mean_score"]
        ax.scatter(x, y, s=90)
        ax.annotate(label, (x, y), xytext=(5, 7), textcoords="offset points")
    ax.set(xlabel="Mean harness runtime per task (min; compute proxy)", ylabel="Mean normalized score", ylim=(0, 1.05), title=f"Score vs runtime • {len(next(iter(task_sets)))} matched dev tasks")
    ax.grid(alpha=.2)
    fig.savefig(a.out/"score_vs_cost.png", dpi=180); plt.close(fig)
    fig, ax = plt.subplots(figsize=(9, max(3.5, .55*len(failures)+1.6)), layout="constrained")
    names, counts = zip(*failures.most_common())
    bars = ax.barh(names, counts, color=["#2b8c75" if n == "Full score" else "#c66748" for n in names])
    ax.bar_label(bars, padding=4); ax.invert_yaxis()
    ax.set(xlabel="Task count", title=f"{a.final}: score and reviewed failure categories")
    fig.savefig(a.out/"failure_breakdown.png", dpi=180); plt.close(fig)


if __name__ == "__main__":
    main()
