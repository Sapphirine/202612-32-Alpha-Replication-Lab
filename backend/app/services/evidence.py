"""Fail-closed execution gate for model output; never synthesizes missing paper rules."""
from __future__ import annotations

import re
import unicodedata

from app.adapters.storage import digest
from app.domain.errors import LabError
from app.domain.models import PaperAnalysis, Verification, RULE_FIELDS

SUPPORTED_RULES = {
    "formation_months": 6,
    "holding_months": 6,
    "gap_months": 0,
    "quantiles": 10,
    "weighting": "equal_monthly",
    "overlapping_cohorts": True,
    "direction": "long_winners_short_losers",
    "universe": "NYSE_AMEX",
}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "", text)
    return " ".join(text.split())


def validate_extraction(analysis: PaperAnalysis, pages: list[dict]) -> None:
    if not analysis.is_target_paper or analysis.publication_year != 1993:
        raise LabError(
            "UNSUPPORTED_PAPER",
            "The uploaded paper was not identified as the supported JT1993 study.",
        )
    title = re.sub(r"[^a-z0-9]+", " ", analysis.title.lower())
    if "returns to buying winners and selling losers" not in title:
        raise LabError(
            "PAPER_IDENTITY_MISMATCH",
            "The extracted title does not match the supported paper.",
        )
    authors = " ".join(analysis.authors).lower()
    if "jegadeesh" not in authors or "titman" not in authors:
        raise LabError(
            "PAPER_IDENTITY_MISMATCH",
            "The extracted authors do not match the supported paper.",
        )
    page_map = {page["pdf_page"]: normalize(page["text"]) for page in pages}
    source = re.sub(r"[^a-z0-9]+", " ", " ".join(page_map.values()).lower())
    if not all(term in source for term in (
        "jegadeesh",
        "titman",
        "1993",
        "buying winners",
        "selling losers",
    )):
        raise LabError(
            "PAPER_IDENTITY_EVIDENCE",
            "Paper identity is not supported by the uploaded text.",
        )
    if analysis.critical_unknowns:
        details = "; ".join(analysis.critical_unknowns)

        raise LabError(
            "UNRESOLVED_PAPER_RULES",
            f"Unresolved paper rules: {details}. No cloud job was submitted.",
        )
    if analysis.rules.model_dump() != SUPPORTED_RULES:
        raise LabError(
            "UNSUPPORTED_PAPER_RULES",
            "Extracted rules do not match the implemented no-gap 6/6 strategy. No template fallback is allowed.",
        )
    supported = set()
    for item in analysis.evidence:
        quote = normalize(item.quote)
        if not quote or len(quote.split()) > 35 or item.pdf_page not in page_map:
            raise LabError(
                "INVALID_CITATION",
                "A required citation has an invalid page or quote length.",
            )
        if quote not in page_map[item.pdf_page]:
            raise LabError(
                "CITATION_NOT_FOUND",
                "An AI quotation does not occur on its claimed PDF page.",
            )
        supported.add(item.field)
    if supported != RULE_FIELDS:
        raise LabError(
            "INCOMPLETE_EVIDENCE",
            "Every executable rule requires a source-page quotation.",
        )


def validate_verification(verification: Verification) -> None:
    fields = [item.field for item in verification.fields]
    if len(fields) != len(RULE_FIELDS) or set(fields) != RULE_FIELDS:
        raise LabError(
            "INCOMPLETE_AI_VERIFICATION",
            "The second AI pass did not verify every core rule exactly once.",
        )
    if (
        not verification.accepted
        or not verification.identity_supported
        or not verification.summary_supported
        or verification.blocking_issues
        or any(not item.supported for item in verification.fields)
    ):
        raise LabError(
            "AI_VERIFICATION_REJECTED",
            "The evidence-verification pass rejected the analysis. No cloud job was submitted.",
        )


def verify_bundle(bundle: dict, pages: list[dict]) -> None:
    if bundle.get("source_text_sha256") != digest(pages):
        raise LabError(
            "SOURCE_TEXT_CHANGED",
            "The analysis is not bound to this extracted paper text.",
        )
    validate_extraction(PaperAnalysis.model_validate(bundle["analysis"]), pages)
    validate_verification(Verification.model_validate(bundle["verification"]))
    if not all(bundle.get("receipts", {}).get(phase, {}).get("response_id") for phase in ("extract", "verify")):
        raise LabError(
            "AI_RECEIPT_MISSING",
            "Both mandatory AI calls must have recorded provider response identities.",
        )
