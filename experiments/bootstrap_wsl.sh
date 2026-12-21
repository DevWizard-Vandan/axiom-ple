#!/usr/bin/env bash
# Run by the owner inside WSL 2, with Docker Desktop WSL integration enabled.
# This does not submit anything or configure/use paid model credentials.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
source_repo="${1:-/mnt/c/Users/VANDAN/Documents/ChatGPT/Bounty/axiom-ple}"
root="${2:-$HOME/axiom-ple-competition}"
command -v git >/dev/null || { echo 'Install Linux git first.'; exit 1; }
command -v docker >/dev/null || { echo 'Enable Docker Desktop WSL integration first.'; exit 1; }
docker info >/dev/null || { echo 'Start Docker Desktop and enable WSL integration.'; exit 1; }
command -v uv >/dev/null || { echo 'Install uv using https://docs.astral.sh/uv/getting-started/installation/ then restart the terminal.'; exit 1; }
git -C "$source_repo" rev-parse HEAD >/dev/null
mkdir -p "$root"
if [[ ! -e "$root/ple-kit" ]]; then
  git clone --depth 1 https://github.com/google-research/ple.git "$root/ple-kit"
else
  echo "Retaining existing $root/ple-kit; check the version before running."
fi
if [[ ! -e "$root/axiom-ple" ]]; then
  git clone --no-hardlinks "$source_repo" "$root/axiom-ple"
else
  echo "Retaining existing $root/axiom-ple; sync intentionally if needed."
fi
git -C "$root/axiom-ple" config core.autocrlf input
git -C "$root/axiom-ple" config core.symlinks true
uv tool install harbor==0.20.0 --with websockets
cd "$root/ple-kit"
uv run python -m kit validate "$root/axiom-ple"
echo 'Schema validation complete. To configure authorized dataset access, run:'
echo '  uv run hf auth login'
echo 'Use a read token after accepting the gated dataset terms, and never commit the token.'
echo 'A model endpoint and judge are still required for the full official check and dev runs.'
