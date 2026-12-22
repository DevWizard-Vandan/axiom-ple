#!/usr/bin/env bash
# Read-only live monitor. Never starts/stops containers, calls a model, or reads graders.
set -euo pipefail
root="${AXIOM_HOME:-$HOME/axiom-ple-competition}"
python3 - "$root/ple-kit/runs" "${1:-}" <<'PY'
import datetime, json, pathlib, re, subprocess, sys, time

root = pathlib.Path(sys.argv[1]).resolve()
if sys.argv[2]:
    p = (root / sys.argv[2]).resolve()
    if p.parent != root or not p.is_dir():
        raise SystemExit('Pass the basename of a run in ple-kit/runs.')
else:
    runs = [p for p in root.glob('axiom-*') if p.is_dir() and any(p.glob('attempt[0-9]*'))]
    if not runs:
        raise SystemExit('No AXIOM runs found.')
    active = [p for p in runs if not (p / 'results.json').is_file()]
    p = max(active or runs, key=lambda p: p.stat().st_mtime)
attempt = max(p.glob('attempt[0-9]*'), key=lambda a: int(a.name.removeprefix('attempt')))
print(f'Run: {p.name}; {attempt.name}', flush=True)
print('Snapshot:', datetime.datetime.now().astimezone().isoformat(timespec='seconds'), flush=True)
print('Run results.json:', 'present' if (p / 'results.json').is_file() else 'not yet written', flush=True)

log = attempt / 'harbor.log'
if log.is_file():
    st = log.stat()
    print(f'Harbor log: {st.st_size} bytes; last modified {max(0,time.time()-st.st_mtime):.0f}s ago', flush=True)
    # Do not copy arbitrary evaluator output or credentials into this snapshot.
    # Count high-level failure markers without printing their contents.
    with log.open('rb') as f:
        f.seek(max(0, st.st_size - 32768))
        tail = f.read(32768).decode(errors='replace')
    errors = re.findall(r'\b(?:RuntimeError|TimeoutError|ConnectionError|Traceback|RateLimitError|APIStatusError|APITimeoutError)\b', tail)
    print('Harbor recent error indicators:', ', '.join(sorted(set(errors))) or 'none in available tail', flush=True)
else:
    print('Harbor log not created yet.', flush=True)

overlay = attempt / 'task-limits.yaml'
if not overlay.is_file():
    print('Run-specific container label not available yet; trial may still be starting/finished.', flush=True)
    raise SystemExit(0)
match = re.search(r'^\s*plebench\.run:\s*[\'"]?([A-Za-z0-9_.-]{1,64})[\'"]?\s*$', overlay.read_text(), re.M)
if not match:
    print('Could not safely identify the Docker run label; no containers inspected.', flush=True)
    raise SystemExit(0)
label = match.group(1)

def docker(*args, merge_stderr=False):
    try:
        r = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=20)
        return (r.stdout + ('\n' + r.stderr if merge_stderr else '')) if r.returncode == 0 else ''
    except (OSError, subprocess.TimeoutExpired):
        return ''

rows = docker('ps','-a','--filter',f'label=plebench.run={label}','--format','{{.ID}}|{{.Names}}|{{.Status}}').strip().splitlines()
print('--- Run-labelled containers ---', flush=True)
if not rows:
    print('No containers listed (or Docker unavailable). Trial may be starting or already cleaned up.', flush=True)
    raise SystemExit(0)
ids = []
for row in rows:
    print(row, flush=True)
    parts = row.split('|',2)
    if len(parts) != 3:
        continue
    cid,name,status = parts
    if status.startswith('Up '):
        ids.append(cid)
    if name.startswith('plebench-serve-'):
        progress = []
        for raw in docker('logs','--tail','3000',cid,merge_stderr=True).splitlines():
            if not raw.startswith('AXIOM_PROGRESS '):
                continue
            try:
                event = json.loads(raw.removeprefix('AXIOM_PROGRESS '))
                if isinstance(event,dict):
                    fields=('event','elapsed_s','phase','turns','requests','tools','failures','registered_outputs','staged_archives','package_errors','checked_turn','nonempty_files','packed_members','structure_pass','check_unknown','cycle_recoveries','estimated_usd','duration_s','input_tokens','output_tokens','tool_calls','reasoning_chars','finish_reason','output_cap','effort','period','http_status','error_type')
                    progress.append({k:event[k] for k in fields if k in event and isinstance(event[k], (int,float,str,type(None)))})
            except (ValueError, TypeError):
                pass
        prompts = [e for e in progress if e.get('event') == 'member_checkpoint']
        checks = [e for e in progress if e.get('event') == 'zip_checkpoint']
        print('  Retained history: member prompts=%d, ZIP checks=%d, checks with errors=%d, peak packed=%d' %
              (len(prompts), len(checks), sum(bool(e.get('package_errors')) for e in checks),
               max((e['packed_members'] for e in checks if isinstance(e.get('packed_members'),int)),default=0)))
        for prompt in prompts[-6:]:
            turn = prompt.get('turns')
            if not isinstance(turn, int):
                continue
            following = [e for e in progress if e.get('turns') == turn + 1]
            after = next((e for e in following if e.get('event') == 'request_start'), None)
            if after is None:
                continue
            events = [e for e in following if e.get('event') in ('zip_checkpoint','zip_prepare')]
            print('  After prompt at turn %d: ZIP events=%d, failures %s -> %s, packed=%s' %
                  (turn, len(events), prompt.get('failures'), after.get('failures'), after.get('packed_members')))
        delivery = [e['event'] for e in progress if str(e.get('event', '')).startswith('delivery_')]
        if delivery:
            print('  Recent delivery actions:', ', '.join(delivery[-6:]))
        print('  Recent harness progress (new builds only):', flush=True)
        for event in progress[-5:]:
            print('  ' + json.dumps(event), flush=True)
        if not progress:
            print('  No live progress metadata from this snapshot of the harness.', flush=True)
    if name.startswith('plebench-egress-'):
        events = []
        for raw in docker('logs','--tail','1000',cid).splitlines():
            try:
                d=json.loads(raw)
                if d.get('host') == 'api.runpod.ai' and d.get('kind') in ('allowed','closed','refused'):
                    events.append(d)
            except (ValueError, TypeError, AttributeError):
                pass
        closed = [d for d in events if d.get('kind') == 'closed']
        print('  RunPod TLS tunnel events in last 1000 proxy log lines:', len(events), flush=True)
        print('  Closed tunnels:', len(closed), '(NOT necessarily one tunnel per model request)', flush=True)
        for d in events[-5:]:
            t = d.get('t')
            age = f'{max(0,time.time()-t):.0f}s ago' if isinstance(t,(int,float)) else 'unknown time'
            up, down = d.get('bytes_up',0),d.get('bytes_down',0)
            print(f"  {d['kind']}: {age}; bytes sent={up if isinstance(up,int) else '?'} received={down if isinstance(down,int) else '?'}", flush=True)
if ids:
    print('--- Live CPU, RAM and cumulative network I/O ---', flush=True)
    print(docker('stats','--no-stream','--format','{{.Name}} | CPU {{.CPUPerc}} | RAM {{.MemUsage}} | NET {{.NetIO}}',*ids).strip() or 'Docker stats unavailable.', flush=True)
print('Compare another snapshot in 30–60 seconds; network counters alone do not prove completed model calls.', flush=True)
PY
