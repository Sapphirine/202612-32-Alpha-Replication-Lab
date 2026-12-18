import base64
import hashlib
import json
import sqlite3
from dataclasses import replace

import httpx
import pytest

from app.adapters.quantconnect import ALLOWED, QCError, QuantConnectClient
from app.domain.errors import LabError
from app.domain.models import CloudAttachRequest
from conftest import advance
from support.qc_fixture import drive


@pytest.fixture
def cloud(submitted):
    rig, identity = submitted
    row = advance(rig, identity, "CLOUD")
    run = rig.cloud.get("qc_runs", row["cloud_run_id"])
    exp = rig.cloud.get("qc_experiments", run["experiment_id"])
    return rig, identity, run, exp


def test_authentication_uses_hash_not_token(cloud):
    rig, _, _, _ = cloud
    rig.cloud.check_connection()
    headers = rig.remote.calls[0][2]
    expected = hashlib.sha256(f"SECRET_QC:{int(rig.clock())}".encode()).hexdigest()
    assert base64.b64decode(headers["authorization"].split()[1]).decode() == "123:" + expected
    assert "SECRET_QC" not in str(headers) + repr(rig.settings)


@pytest.mark.parametrize("endpoint,operation", [
    ("projects/create", "create_project"), ("compile/create", "create_compile"),
    ("backtests/create", "create_backtest"), ("files/create", "upload:momentum_core.py"),
])
def test_unknown_remote_writes_are_not_replayed(cloud, endpoint, operation):
    rig, identity, run, _ = cloud
    rig.remote.fail_after[endpoint] = True
    for _ in range(40):
        rig.pipeline.tick(); rig.clock.advance()
        current = rig.cloud.get("qc_runs", run["id"])
        if current["status"] == "NEEDS_RECONCILIATION":
            break
    assert current["status"] == "NEEDS_RECONCILIATION" and current["request_inflight"] == operation
    initial_count = rig.remote.count(endpoint)
    for _ in range(3):
        rig.pipeline.tick(); rig.clock.advance()
    assert rig.remote.count(endpoint) == initial_count == 1
    request = CloudAttachRequest(compile_id=next(iter(rig.remote.compiles))) if operation == "create_compile" else CloudAttachRequest()
    rig.cloud.reconcile(run["id"], request)
    advance(rig, identity)
    if endpoint != "files/create":
        assert rig.remote.count(endpoint) == 1
    assert len(rig.ai.calls) == 2


def test_recovery_resumes_known_remote_run_without_new_compute(cloud):
    rig, identity, run, _ = cloud
    drive(rig.cloud, rig.clock, run["id"], until="RUNNING")
    rig.pipeline.recover()
    advance(rig, identity)
    assert rig.remote.count("backtests/create") == 1 and len(rig.ai.calls) == 2


def test_unacknowledged_intent_survives_restart(cloud):
    rig, _, run, _ = cloud
    rig.cloud._change(run["id"], {"status": "SUBMITTING", "request_inflight": "create_project", "resume_status": "PREPARING"})
    rig.pipeline.recover()
    assert rig.cloud.get("qc_runs", run["id"])["status"] == "NEEDS_RECONCILIATION"
    assert not rig.remote.calls


def test_read_failures_pause_then_resume_same_backtest(cloud):
    rig, identity, run, _ = cloud
    drive(rig.cloud, rig.clock, run["id"], until="RUNNING")
    rig.remote.fail_read = 5
    for _ in range(5):
        rig.pipeline.tick(); rig.clock.advance()
    assert rig.cloud.get("qc_runs", run["id"])["status"] == "PAUSED"
    rig.cloud.resume(run["id"])
    advance(rig, identity)
    assert rig.remote.count("backtests/create") == 1


def test_remote_source_changes_prevent_submission(cloud):
    rig, identity, run, _ = cloud
    drive(rig.cloud, rig.clock, run["id"], until="COMPILING")
    row = rig.cloud.get("qc_runs", run["id"])
    rig.remote.files[row["project_id"]]["main.py"] += "\n# changed"
    rig.pipeline.tick()
    assert rig.db.study(identity)["status"] == "FAILED"
    assert rig.remote.count("backtests/create") == 0


@pytest.mark.parametrize("change,code", [
    ("completion", "QC_RESEARCH_NOT_COMPLETE"),
    ("missing_month", "QC_CURVE_INCOMPLETE"),
    ("mismatch", "QC_SUMMARY_MISMATCH"),
    ("runtime_error", "QC_BACKTEST_ERROR"),
])
def test_bad_remote_results_never_become_a_report(cloud, change, code):
    rig, identity, run, _ = cloud
    drive(rig.cloud, rig.clock, run["id"], until="RUNNING")
    data = next(iter(rig.remote.backtests.values()))
    if change == "completion":
        data["result"]["runtimeStatistics"]["ARL.Complete"] = "false"
    elif change == "missing_month":
        data["chart"]["series"]["primary"]["values"].pop()
    elif change == "mismatch":
        data["result"]["runtimeStatistics"]["ARL.Mean.primary"] = "99"
    else:
        data["result"]["error"] = "RAW SECURITY DATA MUST NOT LEAK"
    row = advance(rig, identity, "FAILED")
    assert row["error_code"] == code
    assert "RAW SECURITY" not in row["error_message"]
    with pytest.raises(LabError):
        rig.studies.result(identity)


def test_stopping_cloud_only_detaches_tracking(cloud):
    rig, identity, run, _ = cloud
    drive(rig.cloud, rig.clock, run["id"], until="RUNNING")
    rig.studies.stop(identity)
    rig.pipeline.tick()
    assert rig.db.study(identity)["status"] == "DETACHED"
    assert rig.remote.count("backtests/create") == 1
    assert "nodes/stop" not in ALLOWED


def test_providers_cannot_expose_unapproved_endpoints(cloud):
    rig, _, _, _ = cloud
    with pytest.raises(LabError):
        rig.cloud.client.call("live/create", {})
    with pytest.raises(LabError):
        rig.cloud.client.call("data/read", {})


@pytest.mark.parametrize("status", [301, 401, 403, 429, 500, 503])
def test_http_errors_are_sanitized(cloud, status):
    rig, _, _, _ = cloud
    rig.remote.fail_before["projects/create"] = status
    with pytest.raises(QCError) as error:
        rig.cloud.client.call("projects/create", {"name": "test", "language": "Py"})
    assert rig.remote.count("projects/create") == 1
    assert "PRIVATE DETAIL" not in str(error.value)
    if status in {301, 429, 500, 503}:
        assert error.value.ambiguous


def test_completed_study_and_analysis_are_immutable(submitted):
    rig, identity = submitted
    advance(rig, identity)
    with pytest.raises(sqlite3.IntegrityError):
        with rig.db.connection(write=True) as conn:
            conn.execute("UPDATE studies SET status='QUEUED' WHERE id=?", (identity,))
    with pytest.raises(sqlite3.IntegrityError):
        with rig.db.connection(write=True) as conn:
            conn.execute("UPDATE qc_experiments SET plan_json='{}'")


def test_result_hash_tampering_is_detected(submitted):
    rig, identity = submitted
    row = advance(rig, identity)
    (rig.settings.data_dir / row["artifacts"]["metrics.json"]["key"]).write_text("{}")
    with pytest.raises(LabError, match="changed on disk"):
        rig.studies.result(identity)
