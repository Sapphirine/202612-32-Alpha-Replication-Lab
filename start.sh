#!/usr/bin/env bash
set -euo pipefail
ROOT="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
if [[ ! -x .venv/bin/python ]]; then
  printf 'The project environment is missing. Run: bash setup.sh\n' >&2
  exit 2
fi
exec .venv/bin/python run_local.py "$@"
