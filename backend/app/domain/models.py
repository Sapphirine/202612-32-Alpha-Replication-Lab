"""Public input and provider-output contracts; no implied or default extracted rules."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator

Month = Annotated[str, Field(pattern=r"^(19|20)\d{2}-(0[1-9]|1[0-2])$")]
RuleField = Literal[
    "formation_months", "holding_months", "gap_months", "quantiles",
    "weighting", "overlapping_cohorts", "direction", "universe",
]
RULE_FIELDS = frozenset(RuleField.__args__)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)


class StudyRequest(StrictModel):
    start_month: Month
    end_month: Month
    authorize_ai_and_cloud: Literal[True]

    @model_validator(mode="after")
    def historical_window(self) -> StudyRequest:
        start = pd.Period(self.start_month, "M")
        end = pd.Period(self.end_month, "M")
        if start < pd.Period("2005-01", "M") or end < start:
            raise ValueError("Use an ordered historical window beginning in or after 2005-01.")
        if not 12 <= end.ordinal - start.ordinal + 1 <= 252:
            raise ValueError("Choose 12 to 252 months; risk inference requires at least 60.")
        boundary = (end + 1).start_time + pd.Timedelta(days=7)
        if boundary.date() >= datetime.now(timezone.utc).date():
            raise ValueError("Use closed months with the seven-day collection buffer complete.")
        return self


class Citation(StrictModel):
    field: RuleField
    pdf_page: int = Field(ge=1, le=50)
    quote: str = Field(min_length=1, max_length=500)
    explanation: str = Field(min_length=1, max_length=1500)


class ExtractedRules(StrictModel):
    formation_months: int | None
    holding_months: int | None
    gap_months: int | None
    quantiles: int | None
    weighting: str | None
    overlapping_cohorts: bool | None
    direction: str | None
    universe: str | None


class PaperAnalysis(StrictModel):
    title: str = Field(min_length=1, max_length=400)
    authors: list[str] = Field(max_length=10)
    publication_year: int | None
    is_target_paper: bool
    research_question: str = Field(min_length=1, max_length=2000)
    methodology: str = Field(min_length=1, max_length=4000)
    paper_findings: str = Field(min_length=1, max_length=3000)
    original_sample: str = Field(min_length=1, max_length=1000)
    rules: ExtractedRules
    evidence: list[Citation] = Field(max_length=30)
    critical_unknowns: list[str] = Field(max_length=20)
    limitations: list[str] = Field(max_length=20)


class RuleVerdict(StrictModel):
    field: RuleField
    supported: bool
    reason: str = Field(min_length=1, max_length=1500)


class Verification(StrictModel):
    accepted: bool
    identity_supported: bool
    summary_supported: bool
    fields: list[RuleVerdict] = Field(max_length=8)
    blocking_issues: list[str] = Field(max_length=20)
    caveats: list[str] = Field(max_length=20)


class CloudAttachRequest(StrictModel):
    project_id: int | None = Field(default=None, ge=1)
    compile_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,200}$")
    backtest_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,100}$")


class StopRequest(StrictModel):
    acknowledge_remote_may_continue: Literal[True]
