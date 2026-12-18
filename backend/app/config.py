"""Environment-backed settings for a local, single-user research application."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
VERSION = "0.3.2+ai.qc"


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    openai_api_key: str = field(default="", repr=False)
    openai_model: str = ""
    openai_verifier_model: str = ""
    qc_enabled: bool = False
    qc_user_id: str = ""
    qc_api_token: str = field(default="", repr=False)
    qc_organization_id: str = ""
    qc_poll_seconds: int = 10
    factor_download_enabled: bool = True
    max_pdf_bytes: int = 10 * 1024 * 1024
    max_upload_bytes: int = 11 * 1024 * 1024

    @classmethod
    def from_env(cls) -> Settings:
        load_dotenv(ROOT / ".env", override=False)
        folder = Path(os.getenv("ALPHA_DATA_DIR", "runtime"))
        if not folder.is_absolute():
            folder = ROOT / folder
        model = os.getenv("OPENAI_MODEL", "").strip()
        return cls(
            data_dir=folder.resolve(),
            openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
            openai_model=model,
            openai_verifier_model=os.getenv("OPENAI_VERIFIER_MODEL", model).strip() or model,
            qc_enabled=os.getenv("QC_ENABLE_CLOUD", "false").lower() == "true",
            qc_user_id=os.getenv("QC_USER_ID", "").strip(),
            qc_api_token=os.getenv("QC_API_TOKEN", "").strip(),
            qc_organization_id=os.getenv("QC_ORGANIZATION_ID", "").strip(),
            qc_poll_seconds=max(3, min(120, int(os.getenv("QC_POLL_SECONDS", "10")))),
            factor_download_enabled=os.getenv("FACTOR_DOWNLOAD_ENABLED", "true").lower() == "true",
        )

    @property
    def llm_enabled(self) -> bool:
        return bool(self.openai_api_key and self.openai_model)

    @property
    def qc_configured(self) -> bool:
        return bool(self.qc_user_id.isdigit() and self.qc_api_token and self.qc_organization_id)

    @property
    def ready(self) -> bool:
        return self.llm_enabled and self.qc_enabled and self.qc_configured
