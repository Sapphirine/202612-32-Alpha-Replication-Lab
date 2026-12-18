"""Test-only dependency assembly; production has no offline provider mode."""
from pathlib import Path
from types import SimpleNamespace

import httpx

from app.adapters.database import Database
from app.adapters.llm import PaperAI
from app.adapters.quantconnect import QuantConnectClient
from app.config import Settings
from app.domain.models import StudyRequest
from app.services.cloud import CloudResearch
from app.services.studies import Studies, StudyPipeline
from support.paper_fixture import OfflineAI, pdf_bytes
from support.qc_fixture import Clock, OfflineQC


def create_lab(folder: Path) -> SimpleNamespace:
    settings = Settings(
        data_dir=folder / "runtime", openai_api_key="SECRET_AI", openai_model="offline-model",
        qc_enabled=True, qc_user_id="123", qc_api_token="SECRET_QC", qc_organization_id="test-org",
        qc_poll_seconds=3, factor_download_enabled=False,
    )
    db = Database(settings)
    db.initialize()
    clock, remote, ai_remote = Clock(), OfflineQC(), OfflineAI()
    cloud = CloudResearch(
        settings, db,
        QuantConnectClient(settings, transport=httpx.MockTransport(remote.handler), clock=clock),
        clock=clock,
    )
    studies = Studies(settings, db, cloud)
    pipeline = StudyPipeline(studies, ai=PaperAI(settings, transport=httpx.MockTransport(ai_remote.handler)))
    request = StudyRequest(start_month="2021-01", end_month="2025-12", authorize_ai_and_cloud=True)
    return SimpleNamespace(
        settings=settings, db=db, clock=clock, remote=remote, ai=ai_remote,
        cloud=cloud, studies=studies, pipeline=pipeline, request=request, paper=pdf_bytes(),
    )
