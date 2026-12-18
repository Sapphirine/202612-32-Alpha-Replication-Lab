"""Release, schema, rendering, and storage boundaries independent of live services."""
import ast
import json
import re
import sqlite3
from contextlib import closing

import pytest

from app.adapters.database import Database
from app.adapters.storage import safe_path
from app.config import ROOT, Settings
from app.domain.errors import LabError
from app.domain.models import PaperAnalysis, Verification
from app.services.reporting import summarize
from conftest import advance


def test_application_and_documentation_are_english():
    sources = [ROOT / name for name in ("backend/app", "quantconnect", "frontend", "docs")]
    for folder in sources:
        for path in folder.rglob("*"):
            if path.suffix in {".py", ".js", ".css", ".html", ".md"}:
                assert not re.search(r"[\u3400-\u9fff]", path.read_text()), path


def test_models_have_complete_strict_output_contracts():
    for model in (PaperAnalysis, Verification):
        schema = model.model_json_schema()
        def check(item):
            if isinstance(item, dict):
                if item.get("type") == "object":
                    assert item.get("additionalProperties") is False
                    assert set(item.get("required", [])) == set(item.get("properties", {}))
                for value in item.values():
                    check(value)
            elif isinstance(item, list):
                for value in item:
                    check(value)
        check(schema)


def test_no_source_execution_or_model_generated_code_in_application():
    for path in (ROOT / "backend/app").rglob("*.py"):
        tree = ast.parse(path.read_text())
        assert not any(isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"exec", "eval", "compile"} for node in ast.walk(tree)), path


def test_secrets_are_excluded_from_configuration_repr(rig):
    assert "SECRET_AI" not in repr(rig.settings)
    assert "SECRET_QC" not in repr(rig.settings)


@pytest.mark.parametrize("key", ["../outside", "/tmp/outside", "."])
def test_path_escape_is_rejected(tmp_path, key):
    with pytest.raises(LabError):
        safe_path(tmp_path / "workspace", key)


def test_unknown_database_is_not_overwritten(tmp_path):
    settings = Settings(data_dir=tmp_path)
    db = Database(settings)
    with closing(sqlite3.connect(db.path)) as conn:
        conn.execute("CREATE TABLE private_data (value TEXT)")
    with pytest.raises(RuntimeError, match="Unknown database"):
        db.initialize()
    with closing(sqlite3.connect(db.path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM private_data").fetchone()[0] == 0


def test_verified_analysis_cannot_be_replaced(submitted):
    rig, identity = submitted
    advance(rig, identity, "PREPARING")
    with pytest.raises(sqlite3.IntegrityError):
        with rig.db.connection(write=True) as conn:
            conn.execute("UPDATE studies SET analysis_json='{}' WHERE id=?", (identity,))


def test_html_report_escapes_model_text(submitted):
    rig, identity = submitted
    rig.ai.candidate["paper_findings"] = '<img src=x onerror="alert(1)"><script>BAD</script>'
    advance(rig, identity)
    report = rig.studies.download(identity, "report.html").decode()
    assert "<script>BAD" not in report and "<img src=x" not in report
    assert "&lt;script&gt;BAD" in report


@pytest.mark.parametrize("interval,headline", [
    ((.001, .01), "Positive mean-spread"),
    ((-.01, -.001), "Negative mean-spread"),
    ((-.01, .01), "No clear mean-spread"),
])
def test_interpretation_follows_predeclared_interval(interval, headline):
    result = summarize({"statistics": {
        "ARL.Mean.primary": .005, "ARL.MeanTest.Status": "OK",
        "ARL.MeanTest.lo": interval[0], "ARL.MeanTest.hi": interval[1],
    }})
    assert result["headline"].startswith(headline)
    assert result["alpha_status"] == "NOT_RUN_NO_FACTORS"
    assert "not zero" in result["alpha_message"]


def test_insufficient_inference_is_not_a_zero_estimate():
    result = summarize({"statistics": {"ARL.Mean.primary": .005, "ARL.MeanTest.Status": "INSUFFICIENT_DATA"}})
    assert result["headline"] == "Insufficient statistical evidence"


def test_analysis_and_source_are_bound_to_same_frozen_study(submitted):
    rig, identity = submitted
    row = advance(rig, identity)
    result = rig.studies.result(identity)
    snapshot = json.loads(rig.studies.download(identity, "snapshot.json"))
    assert result["paper_analysis"]["paper_sha256"] == snapshot["paper_sha256"] == row["paper_sha256"]
    assert snapshot["analysis"] == result["paper_analysis"]
    assert snapshot["source_files"]["main.py"].find("market_on_open_order") == -1
