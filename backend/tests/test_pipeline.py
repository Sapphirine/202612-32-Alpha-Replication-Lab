import json
from dataclasses import replace

import pytest

from app.adapters.storage import digest
from app.domain.errors import LabError
from app.services.studies import Studies
from conftest import advance


def test_full_automatic_pipeline_requires_two_model_calls(submitted):
    rig, identity = submitted
    row = advance(rig, identity)
    assert row["status"] == "SUCCEEDED"
    assert len(rig.ai.calls) == 2
    assert [c["text"]["format"]["name"] for c in rig.ai.calls] == ["jt1993_extract", "jt1993_verify"]
    for operation in ("projects/create", "compile/create", "backtests/create"):
        assert rig.remote.count(operation) == 1
    result = rig.studies.result(identity)
    assert len(result["monthly"]) == 60
    assert result["historical_replication"] == "NOT_RUN"
    assert result["statistics"]["ARL.FF3.Status"] == "NOT_RUN_NO_FACTORS"
    assert result["paper_analysis"]["review_kind"] == "AUTOMATED_TWO_PASS_NOT_HUMAN_REVIEW"
    assert len(row["artifacts"]) == 6
    for filename in row["artifacts"]:
        assert rig.studies.download(identity, filename)
    assert rig.remote.leak_probe not in json.dumps(result)
    assert "SECRET_AI" not in json.dumps(result) and "SECRET_QC" not in json.dumps(result)


def test_uploaded_pdf_is_the_actual_model_input(submitted):
    rig, identity = submitted
    advance(rig, identity, "VERIFYING")
    source = json.loads(rig.ai.calls[0]["input"])
    assert "OFFLINE TEST FIXTURE" in source["paper_pages"][0]["text"]
    assert "proposed_analysis" not in source
    assert "tools" not in rig.ai.calls[0]
    assert rig.ai.calls[0]["store"] is False


@pytest.mark.parametrize("change", [
    ("is_target_paper", False), ("publication_year", 2000),
    ("title", "Unrelated trading paper"), ("authors", ["Other Author"]),
    ("critical_unknowns", ["Rebalancing is not specified"]),
])
def test_bad_identity_or_unknowns_never_reach_qc(submitted, change):
    rig, identity = submitted
    rig.ai.candidate[change[0]] = change[1]
    row = advance(rig, identity, "BLOCKED")
    assert row["status"] == "BLOCKED" and not rig.remote.calls
    assert len(rig.ai.calls) == 1


@pytest.mark.parametrize("field,value", [("holding_months", 12), ("gap_months", 1), ("weighting", None), ("quantiles", 5), ("direction", "long_losers")])
def test_unsupported_rules_cannot_fall_back(submitted, field, value):
    rig, identity = submitted
    rig.ai.candidate["rules"][field] = value
    row = advance(rig, identity, "BLOCKED")
    assert row["error_code"] == "UNSUPPORTED_PAPER_RULES"
    assert not rig.remote.calls


@pytest.mark.parametrize("kind", ["quote", "page", "missing", "duplicate_verdict", "semantic", "summary"])
def test_evidence_gate_stops_submission(submitted, kind):
    rig, identity = submitted
    if kind == "quote":
        rig.ai.candidate["evidence"][0]["quote"] = "This sentence does not exist."
    elif kind == "page":
        rig.ai.candidate["evidence"][0]["pdf_page"] = 2
    elif kind == "missing":
        rig.ai.candidate["evidence"].pop()
    elif kind == "duplicate_verdict":
        rig.ai.audit["fields"][-1] = rig.ai.audit["fields"][0]
    elif kind == "semantic":
        rig.ai.audit["accepted"] = False
        rig.ai.audit["fields"][0]["supported"] = False
    else:
        rig.ai.audit["summary_supported"] = False
    advance(rig, identity, "BLOCKED")
    assert not rig.remote.calls


@pytest.mark.parametrize("failure", [401, 429, 500, "timeout"])
def test_provider_failures_are_not_retried(submitted, failure):
    rig, identity = submitted
    rig.ai.failure = failure
    row = advance(rig, identity, "FAILED")
    for _ in range(3):
        assert rig.pipeline.tick() is None
    assert len(rig.ai.calls) == 1 and not rig.remote.calls
    assert "SECRET_AI" not in row["error_message"]


def test_refusal_stops_before_qc(submitted):
    rig, identity = submitted
    rig.ai.refuse = True
    advance(rig, identity, "BLOCKED")
    assert not rig.remote.calls


def test_incomplete_model_response_is_failure(submitted):
    rig, identity = submitted
    rig.ai.incomplete = True
    row = advance(rig, identity, "FAILED")
    assert row["error_code"] == "AI_INCOMPLETE"


def test_crash_during_model_call_is_not_automatically_replayed(submitted):
    rig, identity = submitted
    advance(rig, identity, "EXTRACTING")
    rig.studies.change(identity, {"inflight": "extract"})
    rig.pipeline.recover()
    assert rig.db.study(identity)["status"] == "INTERRUPTED"
    assert rig.pipeline.tick() is None and not rig.ai.calls


def test_duplicate_submission_reuses_study(submitted):
    rig, identity = submitted
    again = rig.studies.create(rig.request, rig.paper, "offline-paper.pdf", "offline-request-001")
    assert again["id"] == identity
    with pytest.raises(LabError, match="different inputs"):
        rig.studies.create(rig.request, rig.paper + b"x", "offline-paper.pdf", "offline-request-001")


def test_cannot_submit_without_ai_even_with_qc(rig):
    flows = Studies(replace(rig.settings, openai_api_key=""), rig.db, rig.cloud)
    with pytest.raises(LabError, match="cannot be skipped"):
        flows.create(rig.request, rig.paper, "paper.pdf", "no-ai-request")
    assert not rig.ai.calls and not rig.remote.calls


def test_queued_cancel_has_no_provider_calls(submitted):
    rig, identity = submitted
    rig.studies.stop(identity)
    rig.pipeline.tick()
    assert rig.db.study(identity)["status"] == "CANCELLED"
    assert not rig.ai.calls and not rig.remote.calls


def test_cancel_during_ai_prevents_next_call_and_cloud(submitted):
    rig, identity = submitted
    original = rig.pipeline.ai.request
    def stopping(*args, **kwargs):
        result = original(*args, **kwargs)
        rig.studies.stop(identity)
        return result
    rig.pipeline.ai.request = stopping
    advance(rig, identity, "CANCELLED")
    assert len(rig.ai.calls) == 1 and not rig.remote.calls


def test_pdf_tampering_is_detected(submitted):
    rig, identity = submitted
    row = rig.db.study(identity)
    (rig.settings.data_dir / row["paper_key"]).write_bytes(b"tampered")
    row = advance(rig, identity, "FAILED")
    assert row["error_code"] == "HASH_MISMATCH" and not rig.ai.calls


def test_model_change_before_execution_is_blocked(submitted):
    rig, identity = submitted
    rig.pipeline.settings = replace(rig.settings, openai_model="changed-model")
    row = advance(rig, identity, "FAILED")
    assert row["error_code"] == "MODEL_CONFIGURATION_CHANGED"
    assert not rig.ai.calls


def test_sources_bind_to_verified_analysis(submitted):
    rig, identity = submitted
    row = advance(rig, identity, "CLOUD")
    run = rig.cloud.get("qc_runs", row["cloud_run_id"])
    exp = rig.cloud.get("qc_experiments", run["experiment_id"])
    assert exp["snapshot"]["analysis_sha256"] == row["analysis_sha256"]
    assert exp["snapshot"]["paper_sha256"] == row["paper_sha256"]
    assert exp["plan"]["universe_cap"] == 0 and exp["plan"]["minimum_price"] == 0
    assert exp["plan"]["account_simulation"] is False
    assert "SECRET_AI" not in json.dumps(exp) and "SECRET_QC" not in json.dumps(exp)


def test_recovery_after_freeze_does_not_duplicate_qc_experiment(submitted):
    rig, identity = submitted
    row = advance(rig, identity, "PREPARING")
    rig.pipeline.tick()
    row = rig.db.study(identity)
    first = rig.cloud.freeze(row)
    second = rig.cloud.freeze(row)
    assert first["id"] == second["id"]
    advance(rig, identity)
    assert rig.remote.count("backtests/create") == 1


def test_old_or_template_inputs_have_no_cloud_freeze_path(submitted):
    rig, identity = submitted
    with pytest.raises(LabError, match="verified AI"):
        rig.cloud.freeze(rig.db.study(identity))
    assert not rig.remote.calls
