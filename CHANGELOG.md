# Changelog

## Publication cleanup — 2026-12-11

- Prepared from the newly supplied working 0.3.2+ai.qc archive; no application-version bump or strategy redesign.
- Preserved production app, frontend, cloud strategy, SQL/API contracts, launcher and pinned runtime requirements byte-for-byte.
- Excluded credentials, virtual environment, private runtime, raw inputs, caches, OS metadata and ad-hoc backups.
- Updated test-only LEAN facade and QC fixture for the production parameter-fingerprint contract.
- Added publishing/security guidance, a staged-content publication checker and release regression tests.
- Replaced stale verification reports with newly measured checks; retained only sanitized saved portfolio outputs.

## Earlier implementation history


## 0.3.2+ai.qc

### Product

- Replaced the multi-screen research workbench with one PDF-to-QC workflow.
- Removed manual/template specifications, demo loading, local-run and approval APIs.
- Made source-grounded extraction and a semantic verification request mandatory.
- Automatically freeze and submit a supported verified study; no separate user approval or experiment screen.
- Automatically fetch and validate public factor archives; unavailable factors explicitly suppress alpha inference.
- Return a combined English paper-analysis and new-sample report.

### Engineering

- New isolated `research.sqlite3` schema with immutable inputs/analysis/terminal records.
- Preserved durable QC write intent, reconciliation, identity/source matching and aggregate-only exports.
- Added in-flight model recovery that never automatically replays a potentially billed call.
- Added a worker heartbeat, bounded body reader, synchronous submission guard and selected-study request isolation.
- Added independent mean-spread HAC inference, separate from factor alpha.
- Reused and tested the supported monthly portfolio ledger; no generated code execution.
- Retained test-only synthetic fixtures for deterministic development, not product execution.

### Compatibility

Use a fresh source and workspace directory. This is a product simplification, not an in-place schema downgrade. Older reports remain in their original folders. Configuration can be copied by reviewing individual entries; never share credentials or copy a virtual environment.

### Known limitations

Actual paid model extraction, QC cloud compilation and real-market execution require account validation. Two automated passes are not human review. Original-sample replication and full-universe economic data certification remain outside the delivered validation evidence. See `verification/TEST_REPORT.md`.
