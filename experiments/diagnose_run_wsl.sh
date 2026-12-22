#!/usr/bin/env bash
# Print bounded evaluator and agent diagnostics without source documents or credentials.
set -euo pipefail
root="${AXIOM_HOME:-$HOME/axiom-ple-competition}"
run="${1:-}"
if [[ -z "$run" ]]; then
  run="$(python3 - "$root/ple-kit/runs" <<'PY'
import pathlib, sys
runs = [p for p in pathlib.Path(sys.argv[1]).glob('axiom-*') if p.is_dir() and (p / 'results.json').is_file()]
if not runs:
    raise SystemExit('No completed AXIOM runs found')
print(max(runs, key=lambda p: (p / 'results.json').stat().st_mtime))
PY
)"
fi
python3 - "$run" <<'PY'
import json, pathlib, re, sys
p = pathlib.Path(sys.argv[1])
if not p.is_dir():
    raise SystemExit(f'Run directory not found: {p}')

def redact(text):
    text = str(text)
    text = re.sub(r'(?i)\bBearer\s+[^\s,;\]"\']+', 'Bearer [REDACTED]', text)
    text = re.sub(r'\b(?:hf_|KGAT_|sk-|AIza|AQ\.)[A-Za-z0-9._-]{12,}', '[REDACTED]', text)
    text = re.sub(r'(?i)((?:MODEL_API_KEY|JUDGE_API_KEY|HF_TOKEN|KAGGLE_API_TOKEN)\s*[:=]\s*)[^\s,;\]"\']+', r'\1[REDACTED]', text)
    text = re.sub(r'\b[a-f0-9]{64}\b', '[64-char hex redacted]', text, flags=re.I)
    text = re.sub(r'<think>.*?(?:</think>|$)', '[reasoning omitted]', text, flags=re.S)
    return text

attempts = sorted(p.glob('attempt[0-9]*'), key=lambda a: int(re.match(r'attempt(\d+)', a.name).group(1)))
if not attempts:
    raise SystemExit('No attempts found')
attempt = attempts[-1]
print(f'Run: {p.name}; latest attempt: {attempt.name}')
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

print('--- Agent execution (tool actions, status, token totals) ---')
for agent in sorted(attempt.glob('jobs/*/*/agent')):
    if not agent.is_dir():
        continue
    print(agent.relative_to(attempt))
    result = agent.parent / 'result.json'
    if result.is_file():
        try:
            info = json.loads(result.read_text()).get('agent_result') or {}
            print('agent metrics:', redact(json.dumps({k: info[k] for k in ('n_input_tokens', 'n_output_tokens', 'n_cache_tokens', 'metadata') if k in info}))[:2000])
        except (ValueError, OSError):
            pass
    # Only participant-owned agent logs. Do not read inputs or verifier files.
    for log in sorted(agent.glob('axiom-*.txt')):
        lines = log.read_text(errors='replace').splitlines()
        relevant = [s for s in lines if s.startswith(('harness:', 'serve status=', 'serve stop condition:', 'serve stack:')) and any(w in s.lower() for w in ('status', 'stop condition', 'error', 'fail', 'context:', 'timeout', 'interrupted', 'token', 'review', 'task tool', 'request', 'axiom:'))]
        print(log.name + ':')
        print(redact('\n'.join(relevant[-45:]))[:4200])
    traj = agent / 'trajectory.json'
    if not traj.is_file():
        print('No trajectory recorded.')
        continue
    try:
        t = json.loads(traj.read_text())
    except (ValueError, OSError):
        print('Unreadable trajectory.')
        continue
    print('trajectory:', redact(t.get('notes', '')), redact(json.dumps(t.get('final_metrics', {}))))
    for step in t.get('steps', [])[-80:]:
        if step.get('source') != 'agent':
            continue
        calls = step.get('tool_calls') or []
        step_id = step.get('step_id', '?')
        for call in calls:
            name = call.get('function_name', '?')
            args = call.get('arguments') or {}
            # Paths and argument keys only; no source/tool output or code body.
            if isinstance(args, dict):
                detail = {k: str(args[k])[:220] for k in ('path', 'file', 'filename', 'name', 'tool') if k in args}
                print(f'  step {step_id}: {name}, keys={list(args)}, paths={redact(json.dumps(detail))}')
                command = args.get('command')
                if isinstance(command, str):
                    # Classify actions without exposing commands, document text,
                    # code, or arbitrary model-generated values.
                    families = []
                    for family, pattern in (
                        ('inventory', r'(?m)(?:^|[;&|]\s*)\s*(?:ls|find|du|tree)\b'),
                        ('text-read', r'\b(?:cat|head|tail|sed|pdftotext|grep)\b'),
                        ('python', r'\bpython(?:3(?:\.\d+)?)?\b'),
                        ('script-or-file-write', r'<<[-]?\s*|(?:^|\s)(?:>>|>)\s*[^&]|\b(?:write_text|write_bytes|to_csv|to_excel|save|open\s*\()'),
                        ('directory-create', r'\bmkdir\b'),
                        ('solver-or-converter', r'\b(?:libreoffice|soffice|pandoc|gmsh|calculix|opensees)\b'),
                    ):
                        if re.search(pattern, command, re.I):
                            families.append(family)
                    print('    command shape:', ','.join(families) or 'other', f'({len(command)} chars)')
                    # File suffixes only; no source paths or command bodies.
                    suffixes = sorted(set(re.findall(r'(?i)\.(?:py|xlsx|csv|pdf|dxf|ifc|docx|json|md|txt|zip)\b', command)))
                    if suffixes:
                        print('    referenced file types:', ','.join(suffixes))
            else:
                print(f'  step {step_id}: {name}')
        for obs in (step.get('observation') or {}).get('results', []):
            val = str(obs.get('content') or '')
            # Report only bounded error indicators, not the returned documents.
            errors = [line for line in val.splitlines() if re.search(r'(?i)\b(error|exception|not found|permission denied|exit code [1-9]|traceback)\b', line)]
            exit_codes = re.findall(r'(?i)\bexit(?:_| )code\s*[:= ]+(-?\d+)', val)
            if exit_codes:
                print('    exit code indicators:', ', '.join(exit_codes[:3]))
            if errors:
                print('    error indicators:', redact(' | '.join(errors[:3]))[:400])
            # The last exception class often matters more than the generic
            # Traceback heading. Print only class names, not exception text.
            classes = re.findall(r'(?m)^\s*([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception))\s*:', val)
            if classes:
                print('    exception classes:', ', '.join(classes[-3:]))
        if not calls and step.get('message'):
            print(f'  step {step_id}: final message: {redact(step["message"])[:1200]}')
PY
