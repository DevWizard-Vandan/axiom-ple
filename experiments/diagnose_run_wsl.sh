#!/usr/bin/env bash
# Print bounded evaluator error diagnostics without task contents or credentials.
set -euo pipefail
root="${AXIOM_HOME:-$HOME/axiom-ple-competition}"
run="${1:-$root/ple-kit/runs/axiom-qwen3-5-4b-20261221-155155}"
python3 - "$run" <<'PY'
import json, pathlib, re, sys
p = pathlib.Path(sys.argv[1])
if not p.is_dir():
    raise SystemExit(f'Run directory not found: {p}')

def redact(text):
    text = str(text)
    text = re.sub(r'(?i)\bBearer\s+[^\s,;\]"\']+', 'Bearer [REDACTED]', text)
    text = re.sub(r'\b(?:hf_|KGAT_|sk-)[A-Za-z0-9_-]{12,}', '[REDACTED]', text)
    text = re.sub(r'(?i)((?:MODEL_API_KEY|JUDGE_API_KEY|HF_TOKEN|KAGGLE_API_TOKEN)\s*[:=]\s*)[^\s,;\]"\']+', r'\1[REDACTED]', text)
    return text

attempts = sorted(p.glob('attempt[0-9]*'), key=lambda a: int(re.match(r'attempt(\d+)', a.name).group(1)))
if not attempts:
    raise SystemExit('No attempts found')
attempt = attempts[-1]
print(f'Latest attempt: {attempt.name}')
log = attempt / 'harbor.log'
if log.exists():
    # Only the end of the runner error log, not the task trajectory or inputs.
    lines = log.read_text(errors='replace').splitlines()
    print('--- Harbor error log tail ---')
    print(redact('\n'.join(lines[-100:]))[:16000])
print('--- Trial exception summaries ---')
for f in attempt.rglob('result.json'):
    try:
        d = json.loads(f.read_text())
    except (ValueError, OSError):
        continue
    ex = d.get('exception_info')
    if not ex:
        continue
    print(f.relative_to(attempt))
    for key in ('exception_type', 'exception_message', 'exception_traceback', 'traceback'):
        if key in ex:
            print(key + ': ' + redact(ex[key])[-6000:])
PY
