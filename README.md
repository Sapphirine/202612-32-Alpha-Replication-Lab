# Alpha Replication Lab

**An evidence-linked paper-to-backtest workflow for one supported momentum strategy.**

Upload the actual text PDF of Jegadeesh and Titman (1993). The application extracts its strategy and source evidence, performs a second AI check, runs the supported implementation on QuantConnect, and generates a report separating the paper's findings from the new historical sample.

This repository packages the user's working **0.3.2+ai.qc** source. The public-release cleanup preserves the production application, frontend, cloud strategy, launcher, and runtime requirements byte-for-byte. It does not introduce a new trading strategy or claim a fresh live-provider run.

## Workflow

```text
Paper PDF + evaluation dates + explicit authorization
    -> structured AI extraction
    -> deterministic rule / quotation checks
    -> second AI evidence verification
    -> real factor retrieval (when available)
    -> QuantConnect compilation and backtest
    -> completion, run-identity and monthly-result checks
    -> HTML report + JSON / CSV artifacts
```

AI extraction is mandatory. There is no template fallback, synthetic product mode, manual approval requirement, arbitrary code generation, live trading, or automatic resource purchase. Unsupported rules block submission. Automated verification can still be wrong.

## Quick start

On macOS/Linux, with `uv` installed:

```bash
bash setup.sh
```

Edit the local `.env` that setup creates. Configure an accessible structured-output model and your QuantConnect account:

```dotenv
OPENAI_API_KEY=your_local_api_key
OPENAI_MODEL=your_accessible_model
OPENAI_VERIFIER_MODEL=
QC_ENABLE_CLOUD=true
QC_USER_ID=your_numeric_user_id
QC_API_TOKEN=your_local_api_token
QC_ORGANIZATION_ID=your_organization_id
```

Then:

```bash
bash start.sh
```

Open the **address printed by the launcher**. Automatic port selection prefers 8000 and does not terminate other applications. The UI requires no Node build or local LEAN installation. An actual research submission requires both provider accounts and explicit authorization; it may incur model charges and consume cloud resources. Offline tests do not use them.

See [Quick start](QUICKSTART.md) for Windows commands, date requirements, configuration and recovery. Keep credentials out of chat, screenshots, Git, issues and pull requests. `.env.example` intentionally contains no real credentials.

## Saved 2021 example

[Example report](examples/2021_results/report.html) · [Monthly CSV](examples/2021_results/portfolio_monthly.csv) · [Summary JSON](examples/2021_results/summary.json)

These are **sanitized, user-supplied saved outputs**, not a newly executed backtest or a production mock path. The cleanup independently checked all 12 months and the five scenario means against the saved statistics. All three strategy source files match the frozen source in the successful saved study.

| Saved measurement | Value |
|---|---:|
| Evaluation period | January–December 2021 |
| Mean gross monthly spread | 1.829% |
| Mean primary net monthly spread | 1.533% |
| Evaluated months | 12 |
| Minimum reported eligible universe | 1,292 |
| Carried month-end valuations, including warmup | 14 |
| Mean-spread / factor-alpha inference | `INSUFFICIENT_DATA` |

This is a fixed-reference-notional long–short spread, **not account NAV, CAGR, proof of alpha, or original-sample replication**. The implementation requires 60 evaluated months for inference; this saved example has 12. The files exclude account, project, backtest, model-response and internal study identifiers, raw source quotes, factors, and security-level observations. Review provider and course policies before making any repository public.

## Supported research scope

The fixed strategy is 6-month formation / 6-month holding, no gap, monthly equal weights and overlapping winner-minus-loser decile cohorts. Historical provider-defined NYSE/AMEX common-primary-share filtering is not CRSP share-code equivalence. No project universe-count cap or price floor is imposed; full-universe history can be expensive.

Signals require complete real month-end endpoints. For an **existing holding**, the submitted implementation permits the latest available real adjusted close on or before a missing endpoint (`last_observed_close`). It records the number of carried endpoints. This may span multiple missing sessions; stale valuations can distort return timing, volatility and inference. Known delistings, unavailable checks and invalid/unavailable source prices still stop the study. The code does not silently change these policies to obtain a favorable result.

Monthly returns use adjusted-close ratios under a declared provider convention. Primary costs are scenarios: 10 bps per traded dollar and 300 bps annual borrowing. Factor regressions are omitted when valid real factors are unavailable. Original 1965–1989 sample replication remains `NOT_RUN`.

## Architecture

```text
English HTML / CSS / JavaScript
    -> FastAPI
    -> SQLite metadata + local hash-checked files
    -> one file-locked Python worker
        -> bounded PDF parser
        -> model extraction and verification
        -> public factor adapter
        -> QuantConnect project / compile / backtest / polling
        -> deterministic report
```

Each study freezes its inputs and cloud source. Submitted fingerprints are checked through returned backtest parameters (with legacy runtime-statistic compatibility). Unknown remote writes require reconciliation rather than blind replay. Stopping local tracking **does not cancel remote compute**. The application binds localhost and is not a multi-user authenticated service.

## Developer checks

```bash
bash setup.sh --dev
.venv/bin/python scripts/verify.py
```

Before publishing:

```bash
python3 scripts/check_public_repo.py
```

After staging files, check the actual Git index:

```bash
python3 scripts/check_public_repo.py --staged
```

The checker is heuristic, not a security certification. Test fixtures are invented and isolated under `backend/tests/`; external network connections are blocked by default. A lightweight LEAN facade does not establish actual cloud compatibility. See the [current verification report](verification/TEST_REPORT.md) for measured results and limitations.

## Repository map

| Directory | Purpose |
|---|---|
| `backend/app/api` | HTTP contract and request boundaries |
| `backend/app/services` | Study state, evidence, cloud execution and reporting |
| `backend/app/adapters` | Models, PDF, factors, QC, SQLite and files |
| `backend/app/domain` | Typed contracts and errors |
| `quantconnect` | Fixed strategy, portfolio ledger and statistics |
| `frontend` | English single-page UI |
| `backend/tests` | Isolated fixtures, mathematics and integration tests |
| `contracts` | SQL and OpenAPI |
| `examples/2021_results` | Sanitized saved portfolio-level example |
| `docs` | Design, research limitations, security and publishing |

## Documentation and licensing

[Architecture](docs/ARCHITECTURE.md) · [Research scope](docs/RESEARCH_SCOPE.md) · [Development](docs/DEVELOPMENT.md) · [Publishing](docs/PUBLISHING.md) · [Security](SECURITY.md) · [Release provenance](docs/RELEASE_PROVENANCE.md)

No open-source license was present in the supplied project, and none has been selected on the owner's behalf. See [License notice](LICENSE_NOTICE.md) before advertising this as open source or granting reuse rights. A public GitHub repository is not itself a software license.
