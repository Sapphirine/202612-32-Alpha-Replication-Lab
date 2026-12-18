import io
import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from app.api.main import create_app
from app.domain.models import StudyRequest
from conftest import advance


@pytest.fixture
def client(rig):
    app = create_app(rig.settings)
    app.state.studies = rig.studies
    with TestClient(app, headers={"X-Alpha-Client": "local-ui"}) as client:
        yield client


def post_study(client, rig, key="api-request-001", options=None, paper=None):
    return client.post("/api/studies", headers={"Idempotency-Key": key},
        files={"paper": ("paper.pdf", paper or rig.paper, "application/pdf")},
        data={"options": json.dumps(options or rig.request.model_dump())})


def test_real_pdf_api_to_result_roundtrip(client, rig):
    created = post_study(client, rig)
    assert created.status_code == 202
    identity = created.json()["id"]
    assert client.get(f"/api/studies/{identity}/results").status_code == 409
    advance(rig, identity)
    detail = client.get(f"/api/studies/{identity}").json()
    assert detail["status"] == "SUCCEEDED"
    assert len(detail["downloads"]) == 6
    result = client.get(f"/api/studies/{identity}/results")
    assert result.status_code == 200
    for name in detail["downloads"]:
        response = client.get(f"/api/studies/{identity}/download/{name}")
        assert response.status_code == 200
        assert "attachment" in response.headers["content-disposition"]
    assert client.get(f"/api/studies/{identity}/download/securities.csv").status_code == 404
    assert "SECRET_AI" not in result.text + json.dumps(detail)
    assert "SECRET_QC" not in result.text + json.dumps(detail)


@pytest.mark.parametrize("path", [
    "/api/demo/setup", "/api/papers/template", "/api/templates/jt1993",
    "/api/experiments", "/api/runs", "/api/cloud/runs", "/api/specs/approve",
    "/api/extractions/manual",
])
def test_removed_shortcuts_are_not_exposed(client, path):
    assert client.post(path, json={}).status_code == 404


def test_only_one_creation_path_in_openapi(client):
    schema = client.get("/openapi.json").json()
    paths = schema["paths"]
    assert "/api/studies" in paths
    assert not any(word in key for key in paths for word in ("template", "demo", "extraction", "approve", "experiment"))


def test_ui_has_no_template_demo_or_manual_approval(client):
    html = client.get("/").text
    assert "Analyze paper &amp; run" in html
    assert "Use JT1993 template" not in html
    assert "Load synthetic demo" not in html
    assert "Approve reviewed revision" not in html
    assert "AI extraction is mandatory" in html
    assert client.get("/assets/app.js").status_code == 200


def test_missing_header_and_cross_origin_requests_blocked(client, rig):
    response = client.post("/api/connections/quantconnect", headers={"X-Alpha-Client": ""})
    assert response.status_code == 403
    response = client.post("/api/connections/quantconnect", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403 and not rig.remote.calls


def test_auth_check_never_creates_project(client, rig):
    response = client.post("/api/connections/quantconnect")
    assert response.status_code == 200
    assert response.json()["compute"] == "NOT_SUBMITTED"
    assert rig.remote.count("projects/create") == 0 and not rig.ai.calls


@pytest.mark.parametrize("change", [
    {"authorize_ai_and_cloud": False}, {"start_month": "1999-01"},
    {"end_month": "2099-01"}, {"end_month": "2021-02"},
    {"skip_ai": True}, {"execution_backend": "local"},
])
def test_request_contract_cannot_skip_gate(client, rig, change):
    response = post_study(client, rig, options=rig.request.model_dump() | change)
    assert response.status_code == 422
    assert not rig.remote.calls and not rig.ai.calls


def test_duplicate_http_submission_returns_one_study(client, rig):
    first = post_study(client, rig)
    second = post_study(client, rig)
    assert first.json()["id"] == second.json()["id"]
    assert len(client.get("/api/studies").json()) == 1


def test_blank_pdf_fails_before_model(client, rig):
    out = io.BytesIO()
    pdf = PdfWriter()
    pdf.add_blank_page(600, 800)
    pdf.write(out)
    result = post_study(client, rig, paper=out.getvalue())
    assert result.status_code == 202
    row = advance(rig, result.json()["id"], "FAILED")
    assert row["error_code"] == "PDF_TEXT_UNAVAILABLE"
    assert not rig.ai.calls and not rig.remote.calls


def test_oversized_body_is_rejected_before_parsing(client):
    response = client.post("/api/studies", content=b"x" * (11 * 1024 * 1024 + 1), headers={"Content-Type": "application/octet-stream"})
    assert response.status_code == 413


def test_health_contains_configuration_not_secrets(client):
    response = client.get("/api/health")
    assert response.status_code == 200 and response.json()["ready"] is True
    assert "SECRET" not in response.text
    assert response.json()["worker_alive"] is False


def test_fresh_unconfigured_application_has_no_keyless_demo(tmp_path):
    from app.config import Settings
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client:
        assert client.get("/api/health").json()["ready"] is False
        assert client.get("/").status_code == 200
        assert client.post("/api/demo/setup", headers={"X-Alpha-Client": "local-ui"}).status_code == 404
