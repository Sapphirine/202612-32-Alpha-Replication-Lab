# Public-release provenance

## Exact input

This package was prepared from the newly uploaded `alpha-replication-lab-v0.3.2-ai-qc.zip`, not an earlier generated release.

Input SHA-256:

```text
6feafb2183fd2e4f86e57f57e1cf632e4e1ced4f0dde5098df81b0d251171702
```

The input contained 18,003 ZIP entries, including a virtual environment, macOS resource files, a populated `.env`, backups and private runtime. These are not public source dependencies. They were excluded without modifying the original archive or the user's computer.

## Preserved behavior

Twenty-eight production files under `backend/app`, `quantconnect`, `frontend` and `contracts` are byte-for-byte unchanged. Ten launcher/configuration/dependency files are also unchanged. See [source-provenance.json](../verification/source-provenance.json) for all 38 paths and hashes.

Application version remains `0.3.2+ai.qc`. No source-format sweep, trading-rule redesign, silent parameter change, database migration or credential-based provider call was performed. Model policies, last-observed-price handling, cloud fingerprint checks and result validation remain those of the supplied working version.

The latest saved completed study contains the same three QuantConnect strategy source files as this repository. Both saved 2021 results agree on all five monthly scenario series. This is a saved-output comparison, not independent market-data attestation or a new live execution.

## Changed development surfaces

- English README, quick-start clarifications, research scope and publishing/security/contribution documentation.
- `.gitignore`, `.gitattributes`, publishing checks and CI check order.
- Test-only `get_parameter` facade support and `parameterSet` in the QC response fixture.
- New regression tests for identity, carried prices, staged secrets and saved-result consistency.
- Newly measured verification records replace the old archive's historical reports.
- An allowlisted saved portfolio example, without account/provider identifiers or source content.

The submitted baseline had 132 passing tests and nine failures caused by the outdated test facade. The release does not hide those failures by weakening production checks; it implements the provider method in test support and reruns the full suite. See the current verification report for final outcomes.

## Excluded content

No actual `.env`, `.venv`, runtime database, uploaded paper, extracted page cache, raw AI response, factor download, security-level market data, user cloud identity, `.git` history, OS metadata or pre-edit backup is distributed. Developer fixtures remain synthetic and isolated; they are not a product mode.

No software license was selected on the owner's behalf. No remote repository was created or pushed. The public-repository checker is a heuristic review aid, not a proof that publication rights or every possible security concern have been resolved.
