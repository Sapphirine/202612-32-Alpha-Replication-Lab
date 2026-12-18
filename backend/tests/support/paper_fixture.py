"""Invented source and provider responses used only in offline tests, not the actual paper."""
from __future__ import annotations

import copy
import json

import httpx

from app.domain.models import RULE_FIELDS

TEXT = """OFFLINE TEST FIXTURE - NOT THE ACTUAL PAPER.
Returns to Buying Winners and Selling Losers: Implications for Stock Market Efficiency
Narasimhan Jegadeesh and Sheridan Titman, 1993.
This invented test document exists only to test the software contracts.
The selected strategy ranks stocks on six months of prior returns.
Each selected portfolio is held for six months.
The selected baseline has no gap between formation and holding.
Stocks are ranked into ten groups.
Stocks are equally weighted and rebalanced monthly within each portfolio.
A new portfolio forms each month and six portfolios overlap.
The strategy buys past winners and sells past losers.
The sample includes stocks listed on NYSE and AMEX.
The original sample is described as 1965 through 1989 in this invented fixture.
This fixture reports no real empirical results and is not scientific evidence.
"""
QUOTES = {
    "formation_months": "The selected strategy ranks stocks on six months of prior returns.",
    "holding_months": "Each selected portfolio is held for six months.",
    "gap_months": "The selected baseline has no gap between formation and holding.",
    "quantiles": "Stocks are ranked into ten groups.",
    "weighting": "Stocks are equally weighted and rebalanced monthly within each portfolio.",
    "overlapping_cohorts": "A new portfolio forms each month and six portfolios overlap.",
    "direction": "The strategy buys past winners and sells past losers.",
    "universe": "The sample includes stocks listed on NYSE and AMEX.",
}


def analysis():
    return {
        "title": "Returns to Buying Winners and Selling Losers: Implications for Stock Market Efficiency",
        "authors": ["Narasimhan Jegadeesh", "Sheridan Titman"], "publication_year": 1993,
        "is_target_paper": True, "research_question": "OFFLINE FIXTURE: test an extraction contract.",
        "methodology": "OFFLINE FIXTURE: rank prior returns and retain overlapping portfolios.",
        "paper_findings": "OFFLINE FIXTURE: no real empirical findings are represented.",
        "original_sample": "1965-1989 (invented test-document statement).",
        "rules": {"formation_months": 6, "holding_months": 6, "gap_months": 0,
            "quantiles": 10, "weighting": "equal_monthly", "overlapping_cohorts": True,
            "direction": "long_winners_short_losers", "universe": "NYSE_AMEX"},
        "evidence": [{"field": key, "pdf_page": 1, "quote": quote,
                      "explanation": "The quoted fixture sentence supports this test value."}
                     for key, quote in QUOTES.items()],
        "critical_unknowns": [], "limitations": ["Invented offline fixture, not a model or market validation."],
    }


def verification():
    return {"accepted": True, "identity_supported": True, "summary_supported": True,
            "fields": [{"field": key, "supported": True, "reason": "Fixture support only."} for key in sorted(RULE_FIELDS)],
            "blocking_issues": [], "caveats": ["Offline mocked provider, not actual AI reasoning."]}


def pdf_bytes(text=TEXT):
    """Construct a small text PDF without adding a runtime dependency to the application."""
    lines = [line.replace("\\", "\\\\").replace("(", r"\(").replace(")", r"\)") for line in text.splitlines()]
    commands = "BT /F1 10 Tf 40 780 Td 13 TL " + " T* ".join(f"({line}) Tj" for line in lines) + " ET"
    stream = commands.encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 820] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        output.extend(f"{offset:010} 00000 n \n".encode())
    output.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(output)


class OfflineAI:
    def __init__(self):
        self.calls = []
        self.candidate = analysis()
        self.audit = verification()
        self.failure = None
        self.refuse = False
        self.incomplete = False

    def handler(self, request):
        assert str(request.url) == "https://api.openai.com/v1/responses"
        payload = json.loads(request.content)
        self.calls.append(payload)
        if self.failure:
            if isinstance(self.failure, int):
                return httpx.Response(self.failure, json={"error": "Private details not to export."})
            raise httpx.ReadTimeout("Offline failure with SECRET_AI", request=request)
        phase = payload["text"]["format"]["name"].rsplit("_", 1)[-1]
        value = copy.deepcopy(self.candidate if phase == "extract" else self.audit)
        content = {"type": "refusal", "refusal": "Fixture refusal"} if self.refuse else {"type": "output_text", "text": json.dumps(value)}
        return httpx.Response(200, json={
            "id": f"resp_offline_{len(self.calls)}", "model": payload["model"],
            "status": "incomplete" if self.incomplete else "completed",
            "usage": {"input_tokens": 100, "output_tokens": 100, "total_tokens": 200},
            "output": [{"type": "message", "content": [content]}],
        })
