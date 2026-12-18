# Contributing

## Local development

Use Python 3.12 or 3.13 and an isolated virtual environment. Install developer dependencies with `bash setup.sh --dev`. Never copy a private runtime or populated `.env` into a branch intended for publication.

Run:

```bash
.venv/bin/python scripts/verify.py
python3 scripts/check_public_repo.py
```

Lint is a separate optional dependency:

```bash
uv pip install --python .venv/bin/python -r requirements-lint.txt
.venv/bin/python -m ruff check .
```

## Change discipline

Keep changes focused and explain the behavior being changed. A numerical change requires an independently justified expected result, a regression test and an update to the research assumptions. Do not edit expected outputs solely to make a failing test pass. Preserve source evidence, old records and input fingerprints. Do not remove integrity or missing-data checks to force successful reports.

Provider integration tests use explicit mocks. A new live call, paid retry or cloud job requires the user's authorization; do not include paid providers in default CI. Never submit live orders.

Before a pull request, inspect `git diff --cached` and run `python3 scripts/check_public_repo.py --staged`. Document remaining validation gaps. The repository's owner must choose a software license before accepting contributions under a stated open-source license.
