# Architecture and invariants

## Product boundary

There is one public research creation endpoint: `POST /api/studies`. It accepts a PDF, evaluation dates, explicit AI/cloud consent, and an idempotency key. The application exposes no manual specification, template, synthetic import, local-run, approval or code-generation endpoint.

FastAPI validates HTTP inputs and persists a study. A separate, file-locked worker advances it. SQLite transactions are short; no HTTP/model work occurs inside a write transaction. A heartbeat thread reports local worker liveness while a bounded model request is running. The worker is single-flight; paused/reconciliation work blocks later studies until resolved or stopped.

## State and content

A study owns its original PDF, parsed page snapshot, two model receipts, accepted analysis, factor provenance, frozen policy, QC identities, events and final artifact checksums. `policy_json` freezes the configured model identities, supported cloud source, accounting assumptions and account binding before a paid call. Inputs, accepted analysis and terminal results are immutable under normal application updates.

`studies` is the user-level lifecycle. `qc_experiments` and `qc_runs` are internal execution records; users do not need to create or approve them separately. QC events record durable stage changes. The database is `research.sqlite3`, schema 1, in a fresh workspace. Older release databases are not silently migrated.

Content hashes detect changed inputs; they are not signatures against a local administrator. Normalized page text is also hashed. The exact parsed pages supplied to both model calls are preserved. Report publication writes files atomically, then commits all metadata and terminal state together. SQLite and the filesystem are not a distributed transaction; unreferenced files can remain after exceptional shutdown.

## Mandatory AI gate

The extractor's output is validated as `PaperAnalysis`. All executable fields are nullable but required: missing evidence produces null/unknowns, not defaults. Target identity and the eight supported rules must pass exact deterministic checks. Every core field needs a short quote found on its stated page after conservative text normalization.

A separate `Verification` request receives the full parsed paper and proposed analysis. It must explicitly support identity, summary and each rule once. A single failure blocks execution. Models cannot approve themselves by setting a public status, generate executable code, use tools, access credentials, or change the allowed strategy.

This second request is an error-reduction measure, not independent scientific certification. The same model may be used; correlated mistakes remain possible. There is no mandatory human approval screen because this release implements the requested automatic workflow. The report makes that distinction explicit.

Before calling a model, the worker persists the in-flight phase. A restart with such a phase marks the study interrupted rather than retrying a potentially billed request. A response is stored before schema/evidence validation. Provider and semantic failures never fall back to a template.

## QC boundary

Each cloud run gets its own project. Only four repository-owned files are uploaded: `main.py`, `momentum_core.py`, `research_metrics.py`, and a generated `frozen_plan.py`. The last contains JSON values, allowed factor records and a fingerprint, never executable user/model code.

Mutating requests have a durable intent before transmission. Lost create responses lead to reconciliation. Safe reads use bounded exponential backoff and then pause. Reconciliation matches exact project/name/account/source identities using reads. An uncertain compile creation requires an explicit existing compile ID; no new compile is automatically substituted.

The normal pipeline can publish only a matching completion marker, fingerprint, expected month count, complete monthly curves and consistent aggregate means. The submitted `arl_fingerprint` parameter is checked in cloud initialization and returned `parameterSet`; legacy runtime-statistic fingerprints are accepted only without conflicts. The service checks the declared held-price policy and nonnegative filled-endpoint count. These are consistency checks, not cryptographic attestation of the historical cloud data or compiled environment. Security histories, arbitrary provider logs, raw error bodies, benchmark data and Object Store contents are not exported. Final local outputs are normal strategy-level results and own source.

## Interface safety

The UI keeps a selected-study identity, request generation and abort signal. Results from an earlier selection cannot replace the active study. Submission is guarded synchronously before asynchronous file hashing. The browser retains an idempotency key across a lost response; the server binds it to exact inputs.

Dynamic PDF/model/provider text is inserted with `textContent`, not HTML. Reports HTML-escape source content. Downloads use server-defined artifact names and hash-checked paths. Credentials never enter frontend JavaScript.

## Deliberate constraints

Localhost, one user, one worker, no public authentication, no scheduler, no database server, no generated code execution, no broker trading and no automatic compute purchases. Live API account compatibility and full-market performance require actual account testing; mocks cannot establish them.
