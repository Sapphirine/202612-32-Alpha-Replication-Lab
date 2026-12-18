"""All default tests use isolated workspaces and prohibit external network connections."""
from __future__ import annotations

import os
import socket
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "quantconnect"))
os.environ["ALPHA_DATA_DIR"] = tempfile.mkdtemp(prefix="arl-test-api-")
for key in ("OPENAI_API_KEY", "OPENAI_MODEL", "QC_USER_ID", "QC_API_TOKEN", "QC_ORGANIZATION_ID"):
    os.environ[key] = ""
os.environ["QC_ENABLE_CLOUD"] = "false"

from app.adapters.database import Database
from app.adapters.factors import FactorSource
from app.adapters.llm import PaperAI
from app.adapters.quantconnect import QuantConnectClient
from app.config import Settings
from app.domain.models import StudyRequest
from app.services.cloud import CloudResearch
from app.services.studies import Studies, StudyPipeline
from support.data import parse_csv
from support.paper_fixture import OfflineAI, pdf_bytes
from support.qc_fixture import Clock, OfflineQC


@pytest.fixture(autouse=True)
def block_external_sockets(monkeypatch):
    original = socket.socket.connect
    def guarded(sock, address):
        if isinstance(address, tuple) and address[0] not in {"127.0.0.1", "localhost", "::1"}:
            raise AssertionError("Tests must not contact live services")
        return original(sock, address)
    monkeypatch.setattr(socket.socket, "connect", guarded)


@pytest.fixture
def rig(tmp_path):
    from support.lab import create_lab
    return create_lab(tmp_path)


def advance(rig, study_id, until="SUCCEEDED", limit=80):
    for _ in range(limit):
        row = rig.db.study(study_id)
        if row["status"] == until:
            return row
        if row["status"] in {"FAILED", "BLOCKED", "INTERRUPTED", "CANCELLED", "DETACHED"}:
            raise AssertionError(f"Unexpected {row['status']}: {row['error_code']} {row['error_message']}")
        rig.pipeline.tick()
        rig.clock.advance()
    raise AssertionError(f"Study did not reach {until}: {rig.studies.detail(study_id)}")


@pytest.fixture
def submitted(rig):
    study = rig.studies.create(rig.request, rig.paper, "offline-paper.pdf", "offline-request-001")
    return rig, study["id"]


@pytest.fixture
def oracle():
    equity, _ = parse_csv((ROOT / "backend/tests/fixtures/synthetic_returns.csv").read_bytes(), "equity_monthly")
    factors, _ = parse_csv((ROOT / "backend/tests/fixtures/synthetic_factors.csv").read_bytes(), "factor_monthly")
    return equity, factors
