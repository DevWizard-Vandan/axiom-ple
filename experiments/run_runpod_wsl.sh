#!/usr/bin/env bash
# One legitimate, credit-budgeted GLM-5.3 public endpoint experiment.
# No GPU pod, no idle GPU billing, no Vertex calls, no submission/export.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
source_repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
root="${AXIOM_HOME:-$HOME/axiom-ple-competition}"
probe_only=0
if [[ "${1:-}" == --probe-only ]]; then
  probe_only=1
  shift
fi
task="${1:-wind-diaphragm-shear}"
[[ "$task" =~ ^[a-z0-9-]+$ ]] || { echo 'Pass exactly one official dev task ID'; exit 1; }
[[ -d "$root/ple-kit/.git" ]] || { echo 'Run bootstrap_wsl.sh first'; exit 1; }
command -v uv >/dev/null
if [[ "$probe_only" == 0 ]]; then
  command -v docker >/dev/null
  docker info >/dev/null
fi
cd "$root/ple-kit"
# Judge tasks would add an uncapped LLM judge request, so reject them here.
uv run python - "$task" <<'PY'
import sys, yaml
tasks = yaml.safe_load(open('eval/dev_set.yaml'))['tasks']
if not any(t['id'] == sys.argv[1] and t['grading'] == 'checks' for t in tasks):
    raise SystemExit('This capped experiment accepts only one deterministic-check dev task.')
PY
echo 'RunPod GLM-5.3 public Model API. Confirm your promotional credits apply to Model APIs.'
if [[ "$probe_only" == 1 ]]; then
  echo 'Probe only: two small synthetic requests, no benchmark or Docker build.'
else
  echo 'V8: incremental ZIP generation and repair, low reasoning, 6144 output tokens/call (8192 on truncation recovery), 240s call watchdog, 45-minute model-call window. This run has a conservative ~$4 model-call guard for the benchmark; the probe and kit smoke checks are additional small requests. It is not a provider-side hard billing cap.'
fi
read -r -p 'Type YES to proceed using available RunPod credits only (do not enable auto-refill): ' confirmed
[[ "$confirmed" == YES ]] || { echo 'Cancelled before API calls'; exit 0; }
umask 077
mkdir -p "$root/local-private"
chmod 700 "$root/local-private"
envfile="$root/local-private/runpod.env"
if [[ ! -f "$envfile" ]]; then
  read -r -s -p 'Paste your RunPod API key (hidden, not in command history): ' key; echo
  [[ "$key" =~ ^[a-zA-Z0-9._-]{12,256}$ ]] || { echo 'Unexpected API key format'; exit 1; }
  printf 'MODEL_API_KEY=%s\n' "$key" > "$envfile"
  unset key
fi
chmod 600 "$envfile"
url='https://api.runpod.ai/v2/b1dd8hy2hqo1nb/openai/v1'
echo 'Probing authenticated streamed function calls and tool-result round-trip using synthetic input only...'
uv run --no-project --with 'openai==3.26.1' --with 'websockets==15.0.1' python - "$source_repo" "$envfile" "$url" <<'PY'
import asyncio, os, pathlib, secrets, sys
import openai
sys.path.insert(0, sys.argv[1])
os.environ.update(MODEL_NAME='glm-5.3', MODEL_BASE_URL=sys.argv[3], MODEL_API_KEY=pathlib.Path(sys.argv[2]).read_text().strip().split('=',1)[1], MAX_OUTPUT_TOKENS='2048', REASONING_EFFORT='low')
import baseline as core

class Session:
    final_message = ''
    def time_left(self): return 180

async def main():
    a = core.Agent(Session())
    a.token_limit = 'max_tokens'
    a.tools = [core.tool('synthetic_ping','Return a marker for a test integer.',['value'],value={'type':'integer'})]
    a.messages = [{'role':'user','content':'Call synthetic_ping with value 7, then repeat the returned marker exactly.'}]
    print('Phase 1: streamed required tool invocation', flush=True)
    first = await a.stream(a.messages,'required',0)
    if not first.finish or len(first.calls) != 1:
        raise SystemExit('Probe failed: expected one complete streamed tool call.')
    call = next(iter(first.calls.values()))
    if call['name'] != 'synthetic_ping' or core.parse_arguments(call) != {'value':7}:
        raise SystemExit('Probe failed: incorrect tool name or arguments.')
    marker = 'SYNTH-' + secrets.token_hex(5).upper()
    a.messages += [first.message(), {'role':'tool','tool_call_id':call['id'],'content':marker}]
    print('Phase 2: streamed tool-result round-trip', flush=True)
    second = await a.stream(a.messages,'auto',0)
    if not second.finish or second.calls or marker not in second.text:
        raise SystemExit('Probe failed: tool-result round-trip did not verify.')
    print('PASS: both streamed calls and correct tool result; usage reporting:', 'present' if first.usage and second.usage else 'missing or partial')

try:
    asyncio.run(main())
except openai.APIStatusError as exc:
    raise SystemExit(f'RunPod probe stopped, HTTP {exc.status_code}; check endpoint availability, API key permissions and credits in RunPod. No benchmark was started.') from None
except (openai.OpenAIError, core.CutOff, core.StreamCut) as exc:
    raise SystemExit(f'RunPod probe stopped: {type(exc).__name__}. No benchmark was started.') from None
PY

if [[ "$probe_only" == 1 ]]; then
  echo 'Probe completed. Verify the credit deduction in RunPod billing before starting the benchmark.'
  exit 0
fi

files=(baseline.py engineering.py harness.py serve.py taskbridge.py task_inspect.py task_render.py task_source.py task_contract.py task_package.py requirements.txt)
fingerprint="$(cd "$source_repo" && { sha256sum "${files[@]}" submission.yaml experiments/run_runpod_wsl.sh; git rev-parse HEAD; } | sha256sum | cut -c1-10)"
variant="$root/axiom-local-glm53-v8-$fingerprint"
if [[ ! -e "$variant" ]]; then
  uv run python "$source_repo/experiments/make_variant.py" "$source_repo" "$variant" \
    --model openai-compatible/glm-5.3 --model-base-url "$url" --mode full --name "axiom-glm53-v8-$fingerprint" \
    --max-turns 180 --audit-turns 16 --max-output-tokens 6144 --compact-at 60000 --effort low
  for f in "${files[@]}"; do cp -- "$source_repo/$f" "$variant/$f"; done
  uv run python - "$variant/submission.yaml" <<'PY'
import pathlib, sys, yaml
p = pathlib.Path(sys.argv[1]); d = yaml.safe_load(p.read_text())
d['env'].update(AXIOM_ROLLING_CONTEXT='1', AXIOM_CONTEXT_WINDOW='262144', AXIOM_RESULT_CHARS='12000', AXIOM_DELIVERY_FIRST='1', AXIOM_STAGE_ZIP='1', AXIOM_LOCAL_CONTEXT_TARGET='24000', AXIOM_RECOVERY_OUTPUT_CAP='8192', AXIOM_CHAT_MAX_TOKENS='1', AXIOM_LOCAL_COST_LIMIT_USD='4.0', AXIOM_INPUT_USD_PER_M='0.77', AXIOM_OUTPUT_USD_PER_M='2.42', AXIOM_LOCAL_REQUEST_LIMIT='180', AXIOM_LOCAL_WALL_LIMIT_SEC='2700', AXIOM_LOCAL_CALL_LIMIT_SEC='240', AXIOM_CYCLE_GUARD='1', AXIOM_LIVE_PROGRESS='1')
p.write_text(yaml.safe_dump(d, sort_keys=False), encoding='utf-8')
PY
  git -C "$variant" add -- "${files[@]}" submission.yaml
  git -C "$variant" -c user.name='AXIOM local experiment' -c user.email='axiom-local@localhost' commit -m 'RunPod GLM-5.3 V8 generator repair dev experiment'
fi
echo "Local dev variant: $variant"
uv run python -m kit validate "$variant"
uv run python -m kit check "$variant" --env-file "$envfile" --cancel-test
command -v harbor >/dev/null || uv tool install harbor==0.20.0 --with websockets
uv run python eval/run.py "$variant" --env-file "$envfile" --tasks "$task" --trials 1 --attempts 1 --no-export
