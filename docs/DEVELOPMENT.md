# Development and verification

## Environments

The declared Python range is 3.12–3.13. The startup helper selects 3.13. Runtime requirements are exact pins inherited from the supplied working source, not a hash-locked cross-platform resolver output. A clean installation still needs compatible packages from the registry. Consult `verification/TEST_REPORT.md` for what was actually exercised during this cleanup.

## Offline checks

```bash
bash setup.sh --dev
.venv/bin/python scripts/verify.py
python3 scripts/check_public_repo.py
```

The verification runner clears model/QC credentials in child processes, isolates its workspace and runs dependency checks, Python compilation, pytest and a real localhost launcher check. It records local output under `verification/local-*` (ignored by Git). A dry-run installation against existing packages is not a clean download test.

Default tests use hand-authored paper/response fixtures and invented market data under `backend/tests/`. They block external sockets. The QC fixture now returns `parameterSet` rather than a runtime SHA-256 string, and the AlgorithmImports facade implements `get_parameter`. Those test-support updates match the working production contract; they do not provide a real LEAN runtime.

## Browser checks

```bash
bash setup.sh --browser
.venv/bin/python -m playwright install chromium
.venv/bin/python scripts/ui_smoke.py
```

The supplied browser script distinguishes normal URL navigation from its in-process API bridge. Its providers are mocks. A successful component harness must not be reported as native browser-to-network E2E or a live-market experiment. Local browser installation and OS compatibility still need testing on the target computer.

## Static checks

```bash
uv pip install --python .venv/bin/python -r requirements-lint.txt
.venv/bin/python -m ruff check .
node --check frontend/assets/app.js
bash -n setup.sh start.sh
```

Node is needed only for optional developer syntax checking, not for application startup. The public cleanup preserves production files byte-for-byte rather than applying whole-repository reformatting that would change frozen source fingerprints.

## External acceptance

A valid local configuration is not proof of API, data or compute entitlements. Explicitly authorize live model/QC calls, validate a small experiment, inspect its provenance and retain failures. Never automatically buy resources or run paid calls from CI. Changing source does not alter already frozen studies; keep old records and create a new deliberate study for changed behavior.

## Publishing

See [Publishing](PUBLISHING.md). `check_public_repo.py --staged` examines staged blobs, not only the current working files. Test fixtures and placeholders are permitted, but real credentials are not. The checker does not examine Git history or confer licensing rights.
