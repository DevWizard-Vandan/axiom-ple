#!/usr/bin/env bash
# Zero-cost model endpoint + official kit smoke test. Run manually in WSL2.
# Downloads publicly available Ollama/Caddy images and a model; cannot submit.
# NO paid endpoints, NO public raw model port, NO external tunnels. Local gate
# requires a new random bearer key and the underlying Ollama stays private.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
root="${1:-$HOME/axiom-ple-competition}"
model="${AXIOM_LOCAL_MODEL:-qwen3.5:4b}"
port="${AXIOM_GATE_PORT:-18090}"
network="axiom-local-net"
ollama_container="axiom-local-ollama"
gate_container="axiom-local-gate"
[[ "$model" =~ ^[a-zA-Z0-9._:/-]+$ ]] || { echo 'Invalid local model name'; exit 1; }
[[ "$port" =~ ^[0-9]+$ ]] && ((port >= 1024 && port <= 65535)) || { echo 'Invalid gate port'; exit 1; }
[[ -d "$root/ple-kit/.git" && -d "$root/axiom-ple/.git" ]] || { echo 'Run bootstrap_wsl.sh first'; exit 1; }
command -v docker >/dev/null; command -v uv >/dev/null; command -v curl >/dev/null
docker info >/dev/null
mkdir -p "$root/local-private"
chmod 700 "$root/local-private"
umask 077
envfile="$root/local-private/local.env"
if [[ ! -f "$envfile" ]]; then
  key="$(python3 -c 'import secrets;print(secrets.token_hex(32))')"
  printf 'MODEL_API_KEY=%s\n' "$key" > "$envfile"
fi
chmod 600 "$envfile"
# Read only our own generated local gate key; never print it.
key="$(sed -n 's/^MODEL_API_KEY=//p' "$envfile" | head -n 1)"
[[ "$key" =~ ^[a-f0-9]{64}$ ]] || { echo 'Malformed local gate key; inspect local-private/local.env'; exit 1; }
echo "Docker resource allocation:"
docker info --format 'OS={{.OSType}} CPUs={{.NCPU}} RAM bytes={{.MemTotal}}'
docker network inspect "$network" >/dev/null 2>&1 || docker network create "$network" >/dev/null
docker volume inspect axiom-local-weights >/dev/null 2>&1 || docker volume create axiom-local-weights >/dev/null
if ! docker container inspect "$ollama_container" >/dev/null 2>&1; then
  docker run -d --name "$ollama_container" --network "$network" --gpus all \
    -e OLLAMA_HOST=0.0.0.0:11434 -e OLLAMA_NO_CLOUD=1 -e OLLAMA_NUM_PARALLEL=1 \
    -e OLLAMA_CONTEXT_LENGTH=8192 -e OLLAMA_KEEP_ALIVE=5m \
    -v axiom-local-weights:/root/.ollama ollama/ollama:latest >/dev/null
else
  docker start "$ollama_container" >/dev/null
fi
echo "Downloading/verifying $model (several GB on first run)..."
docker exec "$ollama_container" ollama pull "$model"

cat > "$root/local-private/Caddyfile" <<'CADDY'
:8090 {
    @allowed {
        path /v1/*
        expression `{env.MODEL_API_KEY} != "" && {header.Authorization} == "Bearer " + {env.MODEL_API_KEY}`
    }
    handle @allowed {
        reverse_proxy axiom-local-ollama:11434 {
            header_up Host 127.0.0.1:11434
        }
    }
    handle {
        respond 401
    }
}
CADDY
if ! docker container inspect "$gate_container" >/dev/null 2>&1; then
  # Gate port is reachable by Docker-host routing. Authentication is mandatory;
  # the raw Ollama port is never published.
  MODEL_API_KEY="$key" docker run -d --name "$gate_container" --network "$network" \
    -e MODEL_API_KEY -p "$port:8090" \
    -v "$root/local-private/Caddyfile:/etc/caddy/Caddyfile:ro" caddy:2 >/dev/null
else
  docker start "$gate_container" >/dev/null
fi

url="http://localhost:$port/v1"
echo 'Checking authenticated model endpoint...'
for i in {1..15}; do
  status="$(curl -sS --connect-timeout 2 -o /dev/null -w '%{http_code}' "$url/models" || true)"
  [[ "$status" == 401 ]] && break
  sleep 1
done
[[ "$status" == 401 ]] || { echo "Gate not reachable or did not reject unauthenticated request (status $status)"; exit 1; }
# Header value via stdin; do not expose key in shell output or curl argv.
printf 'header = "Authorization: Bearer %s"\nurl = "%s/models"\n' "$key" "$url" | curl --config - --fail --silent --show-error >/dev/null
echo 'Authenticated model endpoint OK; unauthenticated access rejected.'

cd "$root/ple-kit"
slug="$(printf '%s' "$model" | tr '[:upper:]' '[:lower:]' | tr -c 'a-z0-9-' '-' | cut -c1-25)"
variant="$root/axiom-local-${slug}"
if [[ ! -e "$variant" ]]; then
  uv run python "$root/axiom-ple/experiments/make_variant.py" "$root/axiom-ple" "$variant" \
    --model "openai-compatible/$model" --mode full --name "axiom-${slug}" \
    --max-turns 30 --audit-turns 5 --max-output-tokens 2048 --compact-at 4800 --effort low
fi
echo 'Running official schema validation and Docker check on LOCAL ONLY variant...'
uv run python -m kit validate "$variant"
uv run python -m kit check "$variant" --env-file "$envfile" --model-base-url "$url" --cancel-test
echo 'Official local variant check completed. This is NOT a Kaggle qualification.'
echo "Local variant: $variant"
echo "Model gateway: $url"
echo 'After authenticated dataset access, actual benchmarks can be run with eval/run.py --no-export.'
echo 'To stop only these local services: docker stop axiom-local-gate axiom-local-ollama'
