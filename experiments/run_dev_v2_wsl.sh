#!/usr/bin/env bash
# Reproduce the next zero-cost development experiment without modifying the
# original variant, weights, official kit, or evaluator isolation.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
source_repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
root="${AXIOM_HOME:-$HOME/axiom-ple-competition}"
export AXIOM_HOME="$root"
tasks="${1:-wind-diaphragm-shear}"
[[ "$tasks" =~ ^[a-z0-9-]+(,[a-z0-9-]+)*$ ]] || { echo 'Pass official comma-separated dev task IDs'; exit 1; }
[[ -d "$root/ple-kit/.git" && -f "$root/local-private/local.env" ]] || { echo 'Run bootstrap_wsl.sh and local_check_wsl.sh first'; exit 1; }
command -v uv >/dev/null; command -v docker >/dev/null
docker start axiom-local-ollama axiom-local-gate >/dev/null

# Same local 4B weights; only the model's allocated context changes. The new
# tag leaves qwen3.5:4b and the previous experiment untouched.
base_model='qwen3.5:4b'
model='qwen3.5:4b-axiom16k'
docker exec axiom-local-ollama ollama show "$base_model" >/dev/null
if ! docker exec axiom-local-ollama ollama show "$model" >/dev/null 2>&1; then
  printf 'FROM %s\nPARAMETER num_ctx 16384\n' "$base_model" | \
    docker exec -i axiom-local-ollama sh -c 'set -e; f=$(mktemp); trap '\''rm -f "$f"'\'' EXIT; cat > "$f"; ollama create "$1" -f "$f"' sh "$model"
fi
echo 'Local context configuration:'
docker exec axiom-local-ollama ollama show "$model" --parameters

# Hash the exact source snapshot (including uncommitted changes from the
# Windows workspace) so reruns of the same variant are reproducible.
files=(baseline.py engineering.py harness.py serve.py taskbridge.py task_inspect.py task_render.py task_source.py task_contract.py requirements.txt)
fingerprint="$(cd "$source_repo" && { sha256sum "${files[@]}" submission.yaml experiments/run_dev_v2_wsl.sh; git rev-parse HEAD; } | sha256sum | cut -c1-10)"
variant="$root/axiom-local-qwen4b-v2-$fingerprint"
cd "$root/ple-kit"
if [[ ! -e "$variant" ]]; then
  uv run python "$source_repo/experiments/make_variant.py" "$source_repo" "$variant" \
    --model "openai-compatible/$model" --mode full --name "axiom-qwen4b-v2-$fingerprint" \
    --max-turns 90 --audit-turns 12 --max-output-tokens 4096 --compact-at 10500 --effort low
  for f in "${files[@]}"; do
    cp -- "$source_repo/$f" "$variant/$f"
  done
  uv run python - "$variant/submission.yaml" <<'PY'
import pathlib, sys, yaml
p = pathlib.Path(sys.argv[1])
d = yaml.safe_load(p.read_text())
d['env'].update(AXIOM_ROLLING_CONTEXT='1', AXIOM_CONTEXT_WINDOW='16384', AXIOM_RESULT_CHARS='6000')
p.write_text(yaml.safe_dump(d, sort_keys=False), encoding='utf-8')
PY
  # Commit only the explicitly copied harness files and variant config in the
  # separate Linux-native experimental checkout. Never push or submit it.
  git -C "$variant" add -- "${files[@]}" submission.yaml
  git -C "$variant" -c user.name='AXIOM local experiment' -c user.email='axiom-local@localhost' commit -m 'Local v2 rolling-context experiment'
fi
echo "Local v2 variant: $variant"
uv run python -m kit validate "$variant"
export AXIOM_VARIANT="$variant"
status=0
bash "$source_repo/experiments/run_dev_wsl.sh" "$tasks" || status=$?
echo 'Current local model resource usage:'
docker exec axiom-local-ollama ollama ps || true
exit "$status"
