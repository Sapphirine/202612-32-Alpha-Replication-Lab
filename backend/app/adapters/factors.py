"""Fetch and normalize the two fixed public monthly factor files; never invent data."""
from __future__ import annotations

import csv
import io
import math
import re
import zipfile

import httpx
import pandas as pd

from app.adapters.storage import atomic_write, digest, now, sha256
from app.config import Settings
from app.domain.errors import LabError

SOURCES = {
    "ff3": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_CSV.zip",
    "mom": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Momentum_Factor_CSV.zip",
}


def parse_monthly_zip(content: bytes, kind: str) -> dict[str, dict[str, float]]:
    if kind not in SOURCES:
        raise ValueError("Unknown factor source")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = [item for item in archive.infolist() if not item.is_dir()]
            if len(entries) != 1 or not entries[0].filename.lower().endswith(".csv"):
                raise ValueError("Expected one CSV")
            if entries[0].file_size > 8 * 1024 * 1024 or entries[0].flag_bits & 1:
                raise ValueError("Oversized or encrypted archive")
            text = archive.read(entries[0]).decode("utf-8-sig")
    except (ValueError, UnicodeError, zipfile.BadZipFile, RuntimeError):
        raise LabError(
            "FACTOR_ARCHIVE_INVALID",
            "The public factor archive did not match its expected contract.",
        ) from None
    columns = ["mkt_rf", "smb", "hml", "rf"] if kind == "ff3" else ["mom"]
    expected_header = ["mkt-rf", "smb", "hml", "rf"] if kind == "ff3" else ["mom"]
    result = {}
    header_seen = False
    for row in csv.reader(io.StringIO(text)):
        if not row:
            continue
        fields = [item.strip() for item in row]
        if [item.lower() for item in fields[1:]] == expected_header:
            header_seen = True
            continue
        if not re.fullmatch(r"\d{6}", fields[0]):
            continue
        if not header_seen or len(fields) != len(columns) + 1:
            raise LabError("FACTOR_COLUMNS", "Unexpected monthly factor header or row width.")
        stamp = fields[0]
        month = f"{stamp[:4]}-{stamp[4:]}"
        try:
            pd.Period(month, "M")
            values = [float(item) for item in fields[1:]]
        except ValueError:
            raise LabError(
                "FACTOR_VALUES",
                "The public factor file contains an invalid month or value.",
            ) from None
        if month in result or any(not math.isfinite(x) or x in (-99.99, -999.0) for x in values):
            raise LabError(
                "FACTOR_VALUES",
                "Duplicate, missing-sentinel, or nonfinite public factor data.",
            )
        result[month] = dict(zip(columns, (x / 100 for x in values), strict=True))
    if not result:
        raise LabError(
            "FACTOR_EMPTY",
            "No monthly factors were found; no synthetic replacement is used.",
        )
    return result


class FactorSource:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.transport = transport

    def fetch(self, study_id: str, start_month: str, end_month: str) -> dict:
        if not self.settings.factor_download_enabled:
            return self.unavailable("Disabled by backend configuration; alpha inference will not run.")
        try:
            parsed = {}
            provenance = {}
            for kind, url in SOURCES.items():
                with httpx.Client(
                    timeout=30,
                    follow_redirects=False,
                    trust_env=False,
                    transport=self.transport,
                ) as client:
                    with client.stream("GET", url) as response:
                        if response.status_code != 200:
                            raise LabError(
                                "FACTOR_HTTP_ERROR",
                                f"Public factor source returned HTTP {response.status_code}.",
                            )
                        content = bytearray()
                        for chunk in response.iter_bytes():
                            content.extend(chunk)
                            if len(content) > 4 * 1024 * 1024:
                                raise LabError(
                                    "FACTOR_SIZE_LIMIT",
                                    "Public factor response exceeded the download limit.",
                                )
                data = bytes(content)
                key = f"studies/{study_id}/factors/{kind}.zip"
                atomic_write(self.settings.data_dir, key, data)
                parsed[kind] = parse_monthly_zip(data, kind)
                provenance[kind] = {"url": url, "sha256": sha256(data), "storage_key": key}
            months = pd.period_range(
                pd.Period(start_month, "M") - 6,
                end_month,
                freq="M",
            ).astype(str).tolist()
            if any(month not in parsed["ff3"] or month not in parsed["mom"] for month in months):
                raise LabError(
                    "FACTOR_COVERAGE",
                    "Public factors do not cover all requested holding and evaluation months.",
                )
            rows = {month: {**parsed["ff3"][month], **parsed["mom"][month]} for month in months}
            return {
                "status": "AVAILABLE", "rows": rows, "sha256": digest(rows),
                "sources": provenance, "retrieved_at": now(),
                "units": "decimal", "conversion": "Published percentage values divided by 100.",
                "notice": "Current French Data Library snapshot. Provider revisions/CIZ definitions can differ from older files; this is a modern attribution extension.",
            }
        except (httpx.HTTPError, LabError) as exc:
            message = exc.message if isinstance(exc, LabError) else "The public factor source is unreachable."
            return self.unavailable(message)

    @staticmethod
    def unavailable(message: str) -> dict:
        return {"status": "UNAVAILABLE", "rows": {}, "reason": message,
                "notice": "Return statistics may proceed; factor alpha is NOT_RUN_NO_FACTORS, not zero."}
