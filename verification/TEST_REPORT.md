# Verification report — latest working source publication cleanup

Checked on **2026-12-11**. This is a source-cleanup and software-check record, not a new market study or production security certification.

## Basis

The input was the user's newly uploaded `alpha-replication-lab-v0.3.2-ai-qc.zip` (SHA-256 `6feafb2183fd2e4f86e57f57e1cf632e4e1ced4f0dde5098df81b0d251171702`). Earlier generated packages and their test reports are not substituted for this input.

Twenty-eight application/cloud/frontend/contract files and ten launch/configuration/dependency files are byte-identical to the input. The three cloud strategy files also match the successful saved study's frozen source. The publication copy contains no original credentials or private runtime.

## Executed checks

| Check | Observed outcome | Scope |
|---|---|---|
| Original uploaded baseline | **132 passed; 9 failed** | All nine failures came from the test-only AlgorithmImports facade missing `get_parameter`; no claim that the baseline passed |
| Maintained full backend suite | **172 passed; 0 failures/errors/skips** | Existing 141 cases plus 31 publication/working-contract regression cases |
| Offline verification runner | **5 steps passed** | Publication scan, installed dependency checks, Python syntax, full pytest, actual local launcher |
| Actual localhost API + independent worker | **8 checks passed** | Real sockets/processes, startup, static files, configuration gating, port selection, shutdown; no provider job submitted |
| Browser component workflow | **11 checks passed** | Actual UI with a DOM/in-process API bridge and mocked AI/QC; native navigation was attempted and blocked |
| Core numerical comparisons | **Passed in suite** | Hand oracles and separate matrix reference on invented data; not a new real-market run |
| Working identity and valuation rules | **Passed in new tests** | Returned parameter fingerprints, conflicting identities, completion gate, fill-count validation, multi-session carrying, source-date reuse, no future/fill-forward source, known delisting/no-history stops |
| Saved real-study output | **12 months and 5 means checked** | User-supplied saved observations; within the application's absolute `1e-9` / relative `1e-7` chart-aggregate tolerance |
| JavaScript / Bash syntax | **Passed** | `node --check frontend/assets/app.js`; `bash -n setup.sh start.sh` |
| Publication guard | **Passed on publication candidates** | Disallowed paths, common secret patterns, exact original credential-value scan; staged-blob and ignore behavior tested |
| Production source preservation | **38 files unchanged** | Hash comparison against the input; no formatting rewrite or financial-logic edit |

The saved chart values have small serialization/rounding differences from the cloud's reported means (maximum approximately `1.40e-9`). The values were not modified to force equality; `saved-result-check.json` records the differences. Both completed saved 2021 studies have identical monthly outputs. The sample has 12 months, 14 carried endpoint valuations including warmup, and unavailable inference under the 60-month gate.

## Changes that made the tests reflect the current program

The facade implements the `get_parameter` method already used by the user's working strategy. The mocked QC backtest returns the submitted `parameterSet` rather than relying on a runtime SHA-256 field. Production identity and data gates remain unchanged. New tests verify that bad identities and completion markers are still rejected.

The first new saved-result assertion used an unnecessarily strict tolerance; it was corrected to the preexisting application's chart/aggregate tolerance after confirming the saved chart serialization difference. Neither stored market output nor production thresholds were changed.

## Environment and boundaries

Tested environment: **Linux / Python 3.13.5 / SQLite 3.46.1**, using installed dependencies matching the submitted exact runtime requirements. No populated user configuration was used; offline checks clear credentials, use temporary workspaces and mock/block external providers.

- **No new paid model calls, QC authentication, cloud compilation, cloud backtest or factor download.** Saved successful output is supplied by the user, not a new execution here.
- **No fresh registry installation or macOS/Windows run.** Working installation scripts and pins are preserved. Installed-package compatibility is not a cross-platform install guarantee.
- **Native browser navigation was blocked** by the existing administrator policy (`net::ERR_BLOCKED_BY_ADMINISTRATOR`). No policy was altered. Real HTTP tests and browser component tests are separate, not a native end-to-end claim.
- **Ruff was not executed.** The pinned tool installation attempt failed at the available package source. CI includes the lint command, but neither lint success nor remote Actions execution is claimed.
- No coverage percentage, full-universe performance guarantee, legal/licensing certification or open-source license grant.
- A secret-pattern scan is heuristic. Exact known private values were also checked against packaged content without printing them. The owner should still rotate credentials from shared archives and inspect Git history before publication.

## Reproduce

```bash
bash setup.sh --dev
.venv/bin/python scripts/verify.py
python3 scripts/check_public_repo.py --staged
```

Staged mode requires an initialized repository and staged files. Run normal mode for a worktree check or `--release` on the pristine extracted package. Fresh local evidence is written under ignored `verification/local-*` files; this committed report records the distributor's checks.

## Archive acceptance

The separately supplied `GitHub_Ready_Latest_Verification.json` records final ZIP CRC, manifest checks, credential scans and tests from a fresh extraction. Source-stage checks above are not a substitute for that archive receipt.
