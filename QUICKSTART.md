# Quick start

## 1. Use a fresh workspace

This is the cleaned publication copy of the supplied working release. Keep your existing successful project untouched. No live credentials, saved runtime, paper PDF or downloaded factors are distributed. A sanitized portfolio-level example is available under `examples/2021_results/`; it is not a new study or a product bypass.

Extract into a new directory and open the directory containing `setup.sh` and `run_local.py`. Stop the old local launcher with Ctrl+C. Do not copy an old `.venv`, database, or runtime folder.

This release creates `runtime/research.sqlite3`, a deliberately small new schema. It does not downgrade, alter, or migrate the old Workbench database. Keep older source folders and reports as an archive. A previous cloud backtest is not cancelled by closing an old terminal.

## 2. Install dependencies

On macOS/Linux with uv:

```bash
bash setup.sh
```

Setup creates a Python 3.13 virtual environment, installs the pinned requirements, and creates `.env` only if it does not already exist. It preserves existing configuration. First installation needs internet access. The package does not contain a Python interpreter or downloaded dependencies.

On Windows PowerShell:

```powershell
uv python install 3.13
uv venv --python 3.13
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
Copy-Item .env.example .env
```

Only copy `.env.example` when `.env` does not already exist. Bash helpers are not PowerShell scripts. Cross-platform commands must be checked on the target machine; see the verification report.

## 3. Configure both providers

Edit `.env` in your local editor:

```dotenv
OPENAI_API_KEY=your_private_key
OPENAI_MODEL=your_accessible_structured_output_model
OPENAI_VERIFIER_MODEL=

QC_ENABLE_CLOUD=true
QC_USER_ID=your_numeric_user_id
QC_API_TOKEN=your_private_api_token
QC_ORGANIZATION_ID=your_organization_id
QC_POLL_SECONDS=10

FACTOR_DOWNLOAD_ENABLED=true
ALPHA_PORT=auto
```

`OPENAI_MODEL` must be an actual model your account can access that supports the Responses API JSON-schema output used here. No potentially stale model name is silently selected. `OPENAI_VERIFIER_MODEL` is an optional model override, **not an optional verification pass**. Empty means the same configured model performs the second mandatory request. Using another model still does not guarantee independence or correctness.

The QC user ID is not an email address. The organization ID is not a project or backtest ID. Subscription cost alone does not establish API, data, or node permissions. Keep API keys and tokens out of chats, screenshots, Git and shared ZIPs.

The app makes at most one extraction and one verification request per study, with no automatic paid AI retry. A failed or interrupted request can still have been billed. The initial authorization also permits public factor retrieval/upload and one cloud backtest if checks pass. No purchases or live orders are authorized.

## 4. Start

```bash
bash start.sh
```

Windows:

```powershell
.\.venv\Scripts\python.exe run_local.py
```

Open the **actual printed address**, normally `http://127.0.0.1:8000`. Automatic mode chooses an available port when necessary without stopping another process. To override a fixed port from an old configuration:

```bash
bash start.sh --port auto
```

Keep the terminal open. The launcher starts the API and one worker. Restart both through the launcher after changing `.env`. A different port does not permit two workers to share one workspace.

There is no Node/npm or local LEAN requirement. The model and QC credentials are backend-only. A green configuration indicator is not proof of account entitlement. **Check QC access** authenticates and reads projects without compiling or creating compute.

## 5. Submit the paper

Use your authorized copy of:

*Returns to Buying Winners and Selling Losers: Implications for Stock Market Efficiency*, Narasimhan Jegadeesh and Sheridan Titman (1993).

Select a text PDF, up to 10 MiB and 50 pages. Encrypted PDFs and scanned pages needing OCR are not supported. The paper itself is not bundled. Upload rights and provider transmission permission are your responsibility.

Choose a closed evaluation window beginning in or after 2005. The product accepts 12–252 months; primary inference requires at least 60. The end month must have its seven-day completion buffer in the past. The initial 2021–2025 window is a suggested starting value, not a globally unseen holdout or a reported market finding.

Read the fixed assumptions and check the single AI/cloud authorization. Click **Analyze paper & run** once. The app handles the remaining normal steps automatically:

```text
QUEUED -> PARSING -> EXTRACTING -> VERIFYING -> PREPARING
       -> cloud upload / compile / run / collect -> REPORTING -> SUCCEEDED
```

No template, local synthetic run, manual approval, strategy revision or experimental freezing screen is available. Do not expect a `Use JT1993 template` or `Load synthetic demo` button.

The model must extract the paper's actual explanation and support each core rule with page evidence. Unsupported rules and missing evidence **stop before cloud compute**; the app does not make them agree with the target. A second AI model call verifies semantic support. Both passes can still be wrong. Source quotations remain visible in the analysis and report.

## 6. Read results

Held-position endpoint gaps use the explicitly declared `last_observed_close` policy. Multi-session stale marks may affect returns and inference; formation signals still require complete real endpoints. Known delistings and unusable histories still stop execution. Check `ARL.HeldPricePolicy` and `ARL.FilledEndpoints` in result statistics. The saved 2021 example has 12 months and does not pass the 60-month inference gate.

The result opens automatically after a complete cloud run passes validation. It separates:

- AI-extracted observations **from the paper**;
- calculated returns **from the new sample**;
- the cost-adjusted mean-spread test;
- factor-model intercepts, when real factors are available;
- implementation and data limitations.

Downloads: `report.html`, `paper_analysis.json`, `metrics.json`, `portfolio_monthly.csv`, `snapshot.json`, and `source_bundle.zip`.

Reports do not certify true alpha. Cumulative spreads are sums of fixed-notional P&L, not account NAV/CAGR. A platform process can finish while a study fails coverage checks; partial studies are not published as successful research.

## 7. Failure and recovery

| State / error | Meaning and action |
|---|---|
| Configuration required | Fill both providers in `.env`, then restart. No keyless execution path exists. |
| `BLOCKED` | Identity, rules, quotations or semantic verification failed. Inspect the real source; no fallback or auto-approval exists. |
| `AI_PROVIDER_REJECTED` | Check model access, key or quota. No automatic retry. |
| `INTERRUPTED` | A model call was in flight at shutdown. It might have been billed. Explicitly start a new study only after checking the old receipt. |
| `PDF_TEXT_UNAVAILABLE` | Use a readable text-layer PDF; this build does not perform OCR. |
| `PAUSED` | Safe cloud reads failed. Correct connectivity and choose **Resume safe tracking**. |
| `NEEDS_RECONCILIATION` | A create response was uncertain. **Match existing remote task** uses reads, never a blind resubmission. An uncertain compile may require its exact compile ID. |
| `QC_BUILD_ERROR` | Inspect compilation in the dedicated QC project. Actual cloud compatibility has not been established by offline tests. |
| `QC_BACKTEST_ERROR` | Inspect the actual QC error. Unavailable usable prices or known delistings may stop broad research; last-observed-close valuation is not a guarantee of completion. |
| `QC_CURVE_INCOMPLETE` | Required monthly values are absent or sampled. No interpolation or zero filling. |
| `NOT_RUN_NO_FACTORS` | Real factor snapshot was unavailable. Returns may be available, but alpha is not zero and was not computed. |

Unknown cloud writes are not retried automatically. If read-only matching cannot find a unique remote task, inspect QC before intentionally creating a new study.

**Stop local workflow does not stop remote compute.** It prevents new local actions and publication. An already sent model request may be billed; a QC backtest may continue. Stop the exact backtest in QC as necessary. Detached studies are not silently reattached or rerun.

The single worker handles one nonterminal study at a time. Resolve, resume or stop a paused study before expecting later studies to progress.

## 8. Offline code verification

```bash
bash setup.sh --dev
.venv/bin/python scripts/verify.py
```

Tests use invented fixtures exclusively under `backend/tests`. They do not produce a real-market conclusion and do not expose a demo path in production. The runner clears credentials in subprocesses, uses temporary workspaces and logs results under `verification/local-*`.

Optional syntax/lint and browser checks are documented in [development](docs/DEVELOPMENT.md). Live model and QC calls are intentionally not part of default CI or verification.
