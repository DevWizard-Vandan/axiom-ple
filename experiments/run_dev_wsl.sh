#!/usr/bin/env bash
# Run selected official public dev tasks on the existing zero-cost local model.
# No paid model calls; no artifact export; single-task concurrency by default.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
root="${AXIOM_HOME:-$HOME/axiom-ple-competition}"
variant="${AXIOM_VARIANT:-$root/axiom-local-qwen3-5-4b}"
port="${AXIOM_GATE_PORT:-18090}"
tasks="${1:-wind-diaphragm-shear}"
[[ "$tasks" =~ ^[a-z0-9-]+(,[a-z0-9-]+)*$ ]] || { echo 'Pass a comma-separated list of official dev task IDs'; exit 1; }
[[ -d "$root/ple-kit" && -d "$variant" && -f "$root/local-private/local.env" ]] || { echo 'Run bootstrap_wsl.sh and local_check_wsl.sh first'; exit 1; }
command -v uv >/dev/null || { echo 'Install uv inside WSL'; exit 1; }
command -v harbor >/dev/null || uv tool install harbor==0.20.0 --with websockets
echo "Harbor: $(command -v harbor)"
cd "$root/ple-kit"
uv run python eval/run.py "$variant" \
  --env-file "$root/local-private/local.env" \
  --model-base-url "http://localhost:$port/v1" \
  --tasks "$tasks" --trials 1 --no-export
