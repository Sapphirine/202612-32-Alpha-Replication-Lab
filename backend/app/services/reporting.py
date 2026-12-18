"""Deterministic explanations from computed portfolio statistics, not generated claims."""
from __future__ import annotations

import html
import json


def summarize(result: dict) -> dict:
    stats = result["statistics"]
    mean = stats["ARL.Mean.primary"]
    mean_status = stats.get("ARL.MeanTest.Status", "NOT_RUN")
    if mean_status != "OK":
        headline = "Insufficient statistical evidence"
        message = "The study produced portfolio returns, but the predeclared mean-spread inference was unavailable."
    elif stats["ARL.MeanTest.lo"] > 0:
        headline = "Positive mean-spread evidence in this sample"
        message = "The primary cost-adjusted monthly spread has a positive 95% HAC confidence interval under the stated assumptions."
    elif stats["ARL.MeanTest.hi"] < 0:
        headline = "Negative mean-spread evidence in this sample"
        message = "The primary cost-adjusted monthly spread has a negative 95% HAC confidence interval under the stated assumptions."
    else:
        headline = "No clear mean-spread evidence"
        message = "The 95% HAC confidence interval includes zero. This does not prove that the strategy never works."
    alpha_status = stats.get("ARL.FF3.Status", "NOT_RUN_NO_FACTORS")
    if alpha_status == "OK":
        alpha_message = (
            "The FF3 intercept interval is positive in this specified model and sample."
            if stats["ARL.FF3.lo"] > 0 else
            "The FF3 intercept does not have a strictly positive confidence interval in this sample."
        )
    else:
        alpha_message = f"Risk-adjusted alpha is unavailable ({alpha_status}); it is not zero."
    return {
        "headline": headline, "message": message, "mean_primary_monthly": mean,
        "mean_inference_status": mean_status, "alpha_status": alpha_status,
        "alpha_message": alpha_message,
        "scope": "Subsequent-sample test of the extracted, supported strategy. Original 1965-1989 sample: NOT_RUN.",
        "warning": "AI verification can be wrong. Statistical evidence is conditional on provider data, universe, accounting, costs and model; it is not certification of true alpha or a trading recommendation.",
    }


def build_report(result: dict) -> bytes:
    escape = lambda value: html.escape(str(value), quote=True)
    bundle = result["paper_analysis"]
    analysis = bundle["analysis"]
    interpretation = result["interpretation"]
    citations = "".join(
        "<tr><td>" + escape(item["field"]) + "</td><td>" + escape(item["pdf_page"])
        + "</td><td>" + escape(item["quote"]) + "</td><td>" + escape(item["explanation"]) + "</td></tr>"
        for item in analysis["evidence"]
    )
    monthly = "".join(
        f"<tr><td>{escape(row['month'])}</td><td>{row['net_gross']:.3%}</td><td>{row['net_primary']:.3%}</td></tr>"
        for row in result["monthly"]
    )
    content = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none';style-src 'unsafe-inline'\">"
        "<title>Alpha Replication Lab - Research report</title>"
        "<style>body{font:16px/1.6 system-ui;max-width:1050px;margin:40px auto;padding:24px;color:#172b3a}"
        "h1{line-height:1.2}h2{margin-top:32px}table{border-collapse:collapse;width:100%}"
        "th,td{padding:10px;border-bottom:1px solid #d8e0e8;text-align:left;vertical-align:top}"
        "pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f2f5f7;padding:16px}"
        ".notice{padding:20px;border:1px solid #dab46d;background:#fff8e8}"
        "@media print{body{font-size:11px;margin:0}tr{break-inside:avoid}h2{break-after:avoid}}</style></head><body>"
        "<p>ALPHA REPLICATION LAB / AI-REQUIRED PAPER STUDY</p>"
        f"<h1>{escape(analysis['title'])}</h1>"
        f"<p>Study: {escape(result['study_id'])} | Retrieved: {escape(result['retrieved_at'])}</p>"
        f"<div class='notice'><strong>{escape(interpretation['headline'])}</strong>"
        f"<p>{escape(interpretation['message'])}</p><p>{escape(interpretation['alpha_message'])}</p>"
        f"<p>{escape(interpretation['scope'])}</p><p>{escape(interpretation['warning'])}</p></div>"
        "<h2>What the uploaded paper says</h2>"
        f"<h3>Research question</h3><p>{escape(analysis['research_question'])}</p>"
        f"<h3>Method and original sample</h3><p>{escape(analysis['methodology'])}</p><p>{escape(analysis['original_sample'])}</p>"
        f"<h3>Paper findings (AI extraction, not this run)</h3><p>{escape(analysis['paper_findings'])}</p>"
        "<h2>Extracted executable rules</h2><pre>" + escape(json.dumps(analysis["rules"], indent=2)) + "</pre>"
        "<p>Two model calls and quote matching passed. This is automated checking, not human review.</p>"
        "<table><thead><tr><th>Rule</th><th>PDF page</th><th>Exact quote</th><th>Interpretation</th></tr></thead><tbody>"
        + citations + "</tbody></table>"
        "<h2>New experiment: assumptions and results</h2><pre>" + escape(json.dumps(result["plan"], indent=2)) + "</pre>"
        "<h3>Calculated statistics</h3><pre>" + escape(json.dumps(
            result["statistics"],
            indent=2,
        )) + "</pre>"
        "<h3>Monthly portfolio spreads</h3><p>Fixed reference notional; cumulative sums are not compounded NAV or CAGR.</p>"
        "<table><thead><tr><th>Month</th><th>Gross spread</th><th>Primary net spread</th></tr></thead><tbody>"
        + monthly + "</tbody></table>"
        "<h2>Provenance</h2><pre>" + escape(json.dumps({
            "remote": result["remote"], "fingerprint": result["fingerprint"],
            "paper_sha256": bundle["paper_sha256"], "ai_receipts": bundle["receipts"],
            "factor_status": result["factor_status"],
        }, indent=2)) + "</pre>"
        "<h2>Limitations</h2>" + "".join("<p>" + escape(value) + "</p>" for value in result["limitations"])
        + "</body></html>"
    )
    return content.encode()
