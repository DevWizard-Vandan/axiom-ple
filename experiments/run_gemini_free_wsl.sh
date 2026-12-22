#!/usr/bin/env bash
# Free-tier AI Studio development only. No Vertex, paid-model fallback or export.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
source_repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
root="${AXIOM_HOME:-$HOME/axiom-ple-competition}"
mode="${1:-probe}"
model="${2:-gemini-4-hydrogen}"
task="${3:-wind-diaphragm-shear}"
[[ "$mode" =~ ^(diagnose|probe|check|dev)$ ]] || { echo 'Usage: run_gemini_free_wsl.sh [diagnose|probe|check|dev] [gemini-4-hydrogen|gemini-helium] [dev-task-id]'; exit 1; }
[[ "$model" == gemini-4-hydrogen || "$model" == gemini-helium ]] || { echo 'Refused: only the two documented free-tier model IDs are allowed.'; exit 1; }
[[ "$task" =~ ^[a-z0-9-]+$ ]] || { echo 'Invalid dev task ID'; exit 1; }
[[ -d "$root/ple-kit/.git" ]] || { echo 'Run bootstrap_wsl.sh first'; exit 1; }
command -v uv >/dev/null
cd "$root/ple-kit"
if [[ "$mode" == check || "$mode" == dev ]]; then
  command -v docker >/dev/null; docker info >/dev/null
fi
if [[ "$mode" == dev ]]; then
  uv run python - "$task" <<'PY'
import sys, yaml
tasks = yaml.safe_load(open('eval/dev_set.yaml'))['tasks']
if not any(t['id'] == sys.argv[1] and t['grading'] == 'checks' for t in tasks):
    raise SystemExit('This experiment accepts only a deterministic-check dev task; no paid judge is invoked.')
PY
  echo 'Google unpaid API terms allow submitted content and outputs to be used for product improvement and human review.'
  echo 'Do not use this mode if any task inputs are sensitive, confidential, personal, or cannot be shared under the dataset/competition terms.'
  echo 'Review https://aistudio.google.com/docs/terms and your accepted dataset terms before proceeding.'
  read -r -p 'Type CLEARED only if you have verified the selected public dev task is permitted for this use: ' cleared
  [[ "$cleared" == CLEARED ]] || { echo 'Cancelled before sending any task data.'; exit 0; }
fi
echo "AI Studio model: $model; mode: $mode"
echo 'Confirm the API key belongs to a project shown as Free tier / billing disabled in AI Studio.'
echo 'https://aistudio.google.com/usage (check current account-specific quota first)'
echo 'No calls to Carbon, Neon, Vertex or any alternate provider. A key alone cannot prove billing tier.'
read -r -p 'Type FREE to confirm this project cannot incur paid API charges: ' confirmed
[[ "$confirmed" == FREE ]] || { echo 'Cancelled before API calls'; exit 0; }
umask 077
mkdir -p "$root/local-private"
chmod 700 "$root/local-private"
envfile="$(mktemp "$root/local-private/gemini-free.XXXXXXXX")"
trap 'rm -f -- "$envfile"' EXIT
read -r -s -p 'Paste your newly rotated Gemini API key (hidden): ' key; echo
[[ "$key" =~ ^[a-zA-Z0-9._-]{12,256}$ ]] || { echo 'Unexpected API key format'; exit 1; }
printf 'GEMINI_API_KEY=%s\n' "$key" > "$envfile"
unset key
chmod 600 "$envfile"

if [[ "$mode" == diagnose ]]; then
  echo 'Synthetic diagnostics: model metadata, native generation, then OpenAI-compatible text generation unless access, quota, billing or network errors occur.'
  if [[ $# -lt 2 ]]; then
    echo 'Try Hydrogen first, then Helium only if needed; stop on billing, quota, authentication or network errors.'
    python3 "$source_repo/experiments/gemini_diagnose.py" "$envfile" gemini-4-hydrogen gemini-helium
  else
    python3 "$source_repo/experiments/gemini_diagnose.py" "$envfile" "$model"
  fi
  exit 0
fi

# Two requests only, using the actual harness stream accumulator, including
# Gemini's provider-specific thought signature. No PLE materials are sent.
echo 'Synthetic two-turn probe: streamed function invocation and tool-result round-trip...'
uv run --no-project --with 'openai==3.26.1' --with 'websockets==15.0.1' python - "$source_repo" "$envfile" "$model" <<'PY'
import asyncio, os, pathlib, secrets, sys
sys.path.insert(0, sys.argv[1])
os.environ.update(MODEL_NAME=sys.argv[3], MODEL_BASE_URL='https://generativelanguage.googleapis.com/v1beta/openai/', MODEL_API_KEY=pathlib.Path(sys.argv[2]).read_text().strip().split('=', 1)[1], MAX_OUTPUT_TOKENS='2048', REASONING_EFFORT='medium')
import baseline as core
import openai

class Session:
    final_message = ''
    def time_left(self): return 180

async def main():
    a = core.Agent(Session())
    a.token_limit = 'max_tokens'
    a.tools = [core.tool('synthetic_lookup', 'Return a secret test marker for the given integer.', ['value'], value={'type':'integer'})]
    a.messages = [{'role':'system','content':'You are testing a synthetic function-call protocol. Call the requested function and then return its result exactly.'}, {'role':'user','content':'Call synthetic_lookup with value 7. After you receive the result, repeat its marker exactly, with no other text.'}]
    print('Phase 1: streamed tool-call request', flush=True)
    first = await a.stream(a.messages, 'auto', 0)
    if not first.finish or len(first.calls) != 1:
        raise SystemExit('Probe failed: expected one complete streamed function call.')
    call = next(iter(first.calls.values()))
    if call['name'] != 'synthetic_lookup' or core.parse_arguments(call) != {'value':7}:
        raise SystemExit('Probe failed: wrong synthetic function or arguments.')
    marker = 'SYNTH-' + secrets.token_hex(5).upper()
    a.messages += [first.message(), {'role':'tool','tool_call_id':call['id'],'content':marker}]
    await asyncio.sleep(16)
    print('Phase 2: streamed tool-result response', flush=True)
    second = await a.stream(a.messages, 'auto', 0)
    if not second.finish or second.calls or marker not in second.text:
        raise SystemExit('Probe failed: tool-result round-trip was not verified.')
    print('PASS: streamed tool call, exact arguments and tool-result round-trip.')
    print('Usage reporting:', 'present' if first.usage and second.usage else 'missing or partial')

try:
    asyncio.run(main())
except openai.APIStatusError as exc:
    if exc.status_code == 503:
        hint = 'Provider/endpoint unavailable. Use diagnose mode to compare native vs OpenAI-compatible requests.'
    else:
        hint = 'Check key, model entitlement and free quota in AI Studio.'
    raise SystemExit(f'Probe stopped: HTTP {exc.status_code}. {hint} No paid fallback.') from None
except (openai.OpenAIError, core.CutOff, core.StreamCut) as exc:
    raise SystemExit(f'Probe stopped: {type(exc).__name__}. No benchmark was started.') from None
PY
if [[ "$mode" == probe ]]; then
  echo 'Probe complete. No competition data sent. Next: use check for official synthetic Docker tests.'
  exit 0
fi

files=(baseline.py engineering.py harness.py serve.py taskbridge.py task_inspect.py task_render.py task_source.py task_contract.py requirements.txt)
fingerprint="$(cd "$source_repo" && { sha256sum "${files[@]}" submission.yaml experiments/run_gemini_free_wsl.sh; git rev-parse HEAD; } | sha256sum | cut -c1-10)"
variant="$root/axiom-local-${model}-v3-$fingerprint"
if [[ ! -e "$variant" ]]; then
  uv run python "$source_repo/experiments/make_variant.py" "$source_repo" "$variant" \
    --model "gemini/$model" --mode full --name "axiom-${model}-v3-$fingerprint" \
    --max-turns 40 --audit-turns 8 --max-output-tokens 8192 --compact-at 24000 --effort medium
  for f in "${files[@]}"; do cp -- "$source_repo/$f" "$variant/$f"; done
  uv run python - "$variant/submission.yaml" <<'PY'
import pathlib, sys, yaml
p = pathlib.Path(sys.argv[1]); d = yaml.safe_load(p.read_text())
d['env'].update(AXIOM_ROLLING_CONTEXT='1', AXIOM_CONTEXT_WINDOW='65536', AXIOM_RESULT_CHARS='12000', AXIOM_CHAT_MAX_TOKENS='1', AXIOM_LOCAL_REQUEST_LIMIT='45', AXIOM_MIN_CALL_INTERVAL='16', AXIOM_ABORT_ON_429='1')
p.write_text(yaml.safe_dump(d, sort_keys=False), encoding='utf-8')
PY
  git -C "$variant" add -- "${files[@]}" submission.yaml
  git -C "$variant" -c user.name='AXIOM local experiment' -c user.email='axiom-local@localhost' commit -m 'Free-tier Gemini dev-only artifact-contract experiment'
fi
echo "Local dev variant: $variant"
uv run python -m kit validate "$variant"
if [[ "$mode" == check ]]; then
  uv run python -m kit check "$variant" --env-file "$envfile" --cancel-test
else
  command -v harbor >/dev/null || uv tool install harbor==0.20.0 --with websockets
  echo 'One development task; at most 45 model-call attempts in the agent session, 16-second pacing, stop on HTTP 429; no judge, no export.'
  uv run python eval/run.py "$variant" --env-file "$envfile" --tasks "$task" --trials 1 --attempts 1 --no-export
fi
