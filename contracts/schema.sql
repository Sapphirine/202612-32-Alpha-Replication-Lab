PRAGMA foreign_keys = ON;
CREATE TABLE studies (
    id TEXT PRIMARY KEY,
    request_key TEXT NOT NULL UNIQUE,
    request_sha256 TEXT NOT NULL,
    paper_name TEXT NOT NULL,
    paper_key TEXT NOT NULL,
    paper_sha256 TEXT NOT NULL,
    request_json TEXT NOT NULL CHECK(json_valid(request_json)),
    policy_json TEXT NOT NULL CHECK(json_valid(policy_json)),
    policy_sha256 TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'QUEUED','PARSING','EXTRACTING','VERIFYING','PREPARING','CLOUD',
        'REPORTING','SUCCEEDED','BLOCKED','FAILED','INTERRUPTED','CANCELLED','DETACHED'
    )),
    inflight TEXT,
    pages_key TEXT,
    pages_sha256 TEXT,
    extraction_json TEXT CHECK(extraction_json IS NULL OR json_valid(extraction_json)),
    extraction_sha256 TEXT,
    analysis_json TEXT CHECK(analysis_json IS NULL OR json_valid(analysis_json)),
    analysis_sha256 TEXT,
    factor_json TEXT CHECK(factor_json IS NULL OR json_valid(factor_json)),
    cloud_run_id TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN (0,1)),
    artifacts_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(artifacts_json)),
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT,
    CHECK(status <> 'SUCCEEDED' OR (cloud_run_id IS NOT NULL AND analysis_sha256 IS NOT NULL)),
    CHECK(status NOT IN ('SUCCEEDED','BLOCKED','FAILED','INTERRUPTED','CANCELLED','DETACHED') OR finished_at IS NOT NULL)
);
CREATE TABLE study_events (
    study_id TEXT NOT NULL REFERENCES studies(id),
    seq INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(study_id,seq)
);
CREATE TABLE worker_health (
    id INTEGER PRIMARY KEY CHECK(id=1),
    pid INTEGER NOT NULL,
    heartbeat_at TEXT NOT NULL
);
CREATE TABLE qc_experiments (
    id TEXT PRIMARY KEY,
    study_id TEXT NOT NULL UNIQUE REFERENCES studies(id),
    plan_json TEXT NOT NULL CHECK(json_valid(plan_json)),
    plan_sha256 TEXT NOT NULL,
    snapshot_json TEXT NOT NULL CHECK(json_valid(snapshot_json)),
    snapshot_sha256 TEXT NOT NULL,
    account_binding TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE qc_runs (
    id TEXT PRIMARY KEY,
    experiment_id TEXT NOT NULL REFERENCES qc_experiments(id),
    idempotency_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK(status IN (
        'QUEUED','PREPARING','UPLOADING','COMPILING','SUBMITTING','RUNNING','COLLECTING',
        'NEEDS_RECONCILIATION','PAUSED','SUCCEEDED','FAILED','CANCELLED','DETACHED'
    )),
    stage TEXT NOT NULL DEFAULT 'CREATE_PROJECT',
    remote_name TEXT NOT NULL UNIQUE,
    project_id INTEGER,
    compile_id TEXT,
    backtest_id TEXT,
    upload_index INTEGER NOT NULL DEFAULT 0,
    progress REAL NOT NULL DEFAULT 0,
    request_inflight TEXT,
    resume_status TEXT,
    poll_after REAL NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    provider_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(provider_json)),
    result_key TEXT,
    result_sha256 TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT,
    CHECK(status <> 'SUCCEEDED' OR (result_key IS NOT NULL AND result_sha256 IS NOT NULL)),
    CHECK(status NOT IN ('SUCCEEDED','FAILED','CANCELLED','DETACHED') OR finished_at IS NOT NULL)
);
CREATE TABLE qc_events (
    run_id TEXT NOT NULL REFERENCES qc_runs(id),
    seq INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id,seq)
);
CREATE TABLE qc_accesses (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES qc_runs(id),
    action TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX ix_study_status ON studies(status,created_at);
CREATE INDEX ix_qc_due ON qc_runs(status,poll_after,created_at);
CREATE TRIGGER study_input_immutable
BEFORE UPDATE OF request_key,request_sha256,paper_key,paper_sha256,request_json,policy_json,policy_sha256 ON studies
BEGIN SELECT RAISE(ABORT,'Study inputs are immutable.'); END;
CREATE TRIGGER study_terminal BEFORE UPDATE ON studies
WHEN OLD.status IN ('SUCCEEDED','BLOCKED','FAILED','INTERRUPTED','CANCELLED','DETACHED')
BEGIN SELECT RAISE(ABORT,'Completed studies are immutable.'); END;
CREATE TRIGGER study_analysis_immutable BEFORE UPDATE OF analysis_json,analysis_sha256 ON studies
WHEN OLD.analysis_sha256 IS NOT NULL
BEGIN SELECT RAISE(ABORT,'Verified analysis is immutable.'); END;
CREATE TRIGGER qc_experiment_immutable BEFORE UPDATE ON qc_experiments
BEGIN SELECT RAISE(ABORT,'Cloud snapshot is immutable.'); END;
CREATE TRIGGER qc_run_identity_immutable BEFORE UPDATE OF experiment_id,idempotency_key,remote_name ON qc_runs
BEGIN SELECT RAISE(ABORT,'Cloud identity is immutable.'); END;
CREATE TRIGGER qc_run_terminal BEFORE UPDATE ON qc_runs
WHEN OLD.status IN ('SUCCEEDED','FAILED','CANCELLED','DETACHED')
BEGIN SELECT RAISE(ABORT,'Completed cloud runs are immutable.'); END;
PRAGMA user_version = 1;
