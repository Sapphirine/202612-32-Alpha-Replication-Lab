#!/usr/bin/env bash
set -euo pipefail
ROOT="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
REQUIREMENTS=requirements.txt
case "${1:-}" in
  '') ;;
  --dev) REQUIREMENTS=requirements-dev.txt ;;
  --browser) REQUIREMENTS=requirements-browser.txt ;;
  -h|--help) printf 'Usage: bash setup.sh [--dev|--browser]\nInstalls dependencies into .venv and preserves any existing .env.\n'; exit 0 ;;
  *) printf 'Unknown option: %s\n' "$1" >&2; exit 2 ;;
esac
if [[ $# -gt 1 ]]; then printf 'Use at most one setup option.\n' >&2; exit 2; fi
if command -v uv >/dev/null 2>&1; then
  UV="$(command -v uv)"
elif [[ -x "$HOME/.local/bin/uv" ]]; then
  UV="$HOME/.local/bin/uv"
else
  printf 'Install uv first using its official installation instructions:\nhttps://docs.astral.sh/uv/getting-started/installation/\nThen run this script again.\n' >&2
  exit 2
fi
if [[ -d .venv ]]; then
  if [[ ! -x .venv/bin/python ]]; then
    printf 'Existing .venv is not usable on this system. Preserve it under another name, then rerun setup.\n' >&2; exit 2
  fi
  .venv/bin/python -c 'import sys; sys.exit(0 if (3,12) <= sys.version_info[:2] < (3,14) else "Existing .venv needs Python 3.12 or 3.13. Create a fresh environment.")'
else
  "$UV" python install 3.13
  "$UV" venv --python 3.13 .venv
fi
"$UV" pip install --python .venv/bin/python -r "$REQUIREMENTS"
"$UV" pip check --python .venv/bin/python
if [[ ! -e .env ]]; then
  (umask 077; cp .env.example .env)
  printf 'Created .env with remote services disabled.\n'
else
  printf 'Preserved your existing .env.\n'
fi
.venv/bin/python scripts/doctor.py
printf '\nSetup complete. Start with: bash start.sh\n'
if [[ "$REQUIREMENTS" == requirements-browser.txt ]]; then
  printf 'Install the optional test browser with: .venv/bin/python -m playwright install chromium\n'
fi
