"""Make a separate, fresh Git checkout for a controlled local ablation.

No official artifacts are copied or rewritten. Do not submit these variants.
Run all baseline/ablation experiments with eval/run.py --no-export.
"""
import argparse
from pathlib import Path
import subprocess
import yaml


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("destination", type=Path)
    p.add_argument("--model", required=True, help="Actual local or sponsored model_api")
    p.add_argument("--mode", choices=["baseline", "plan", "ledger", "full"], required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--max-turns", type=int, default=160)
    p.add_argument("--audit-turns", type=int, default=12)
    p.add_argument("--max-output-tokens", type=int, default=16384)
    p.add_argument("--compact-at", type=int, default=60000)
    p.add_argument("--effort", default="high")
    p.add_argument("--model-base-url", default="https://llm.example.org/v1", help="Placeholder for an openai-compatible local model; override with kit --model-base-url")
    a = p.parse_args()
    source, dest = a.source.resolve(), a.destination.resolve()
    if dest.exists() or source == dest or source in dest.parents:
        p.error("destination must be a fresh external directory")
    if (source / "artifacts").exists():
        p.error("make variants from the pre-artifact development commit only")
    subprocess.run(["git", "clone", "--no-hardlinks", str(source), str(dest)], check=True)
    y = dest / "submission.yaml"
    d = yaml.safe_load(y.read_text(encoding="utf-8"))
    d["name"], d["model_api"] = a.name, a.model
    if a.model.startswith("openai-compatible/"):
        d["model_base_url"] = a.model_base_url
    else:
        d.pop("model_base_url", None)
    d["env"].update(AXIOM_MODE=a.mode, AXIOM_MAX_TURNS=str(a.max_turns), AXIOM_AUDIT_TURNS=str(a.audit_turns),
                    MAX_OUTPUT_TOKENS=str(a.max_output_tokens), COMPACT_AT_TOKENS=str(a.compact_at), REASONING_EFFORT=a.effort)
    y.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8", newline="\n")
    print(f"Created local variant: {dest}. Validate with official kit before running.")


if __name__ == "__main__":
    main()
