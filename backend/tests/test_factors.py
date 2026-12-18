import io
import zipfile
from dataclasses import replace

import httpx
import pandas as pd
import pytest

from app.adapters.factors import FactorSource, parse_monthly_zip
from app.adapters.storage import digest
from app.domain.errors import LabError
from conftest import advance


def archive(text, name="factor.csv"):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as handle:
        handle.writestr(name, text)
    return output.getvalue()


def factor_files():
    months = pd.period_range("2020-07", "2025-12", freq="M")
    ff3 = ["This is an invented test fixture, not published data.", ",Mkt-RF,SMB,HML,RF"]
    mom = ["This is an invented test fixture, not published data.", ",Mom   "]
    for index, month in enumerate(months):
        stamp = str(month).replace("-", "")
        ff3.append(f"{stamp},{(index % 7 - 3) * .23},{(index % 11 - 5) * .31},{(index % 13 - 6) * .17},.01")
        mom.append(f"{stamp},{(index % 17 - 8) * .29}")
    return {"ff3": archive("\n".join(ff3)), "mom": archive("\n".join(mom))}


def test_monthly_conversion_ignores_annual_section():
    result = parse_monthly_zip(archive(",Mkt-RF,SMB,HML,RF\n202001,1.5,-2,3,0.1\nAnnual Factors\n2020,3,4,5,6"), "ff3")
    assert result == {"2020-01": {"mkt_rf": .015, "smb": -.02, "hml": .03, "rf": .001}}


@pytest.mark.parametrize("row", [
    "202001,nan,1,1,1", "202001,inf,1,1,1", "202001,-99.99,1,1,1",
    "202001,-999,1,1,1", "202013,1,1,1,1", "202001,x,1,1,1",
    "202001,1,1,1", "202001,1,1,1,1\n202001,2,2,2,2",
])
def test_malformed_factors_are_not_silently_fixed(row):
    with pytest.raises(LabError):
        parse_monthly_zip(archive(",Mkt-RF,SMB,HML,RF\n" + row), "ff3")


@pytest.mark.parametrize("data", [b"not a zip", archive("text", "file.txt"), archive("no monthly rows"), archive("202001,1,2,3,4")])
def test_bad_archives_are_rejected(data):
    with pytest.raises(LabError):
        parse_monthly_zip(data, "ff3")


def test_multiple_entries_are_rejected():
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as handle:
        handle.writestr("a.csv", "content")
        handle.writestr("b.csv", "content")
    with pytest.raises(LabError):
        parse_monthly_zip(output.getvalue(), "ff3")


def make_source(rig):
    data = factor_files()
    def handler(request):
        assert request.method == "GET"
        key = "mom" if "Momentum" in str(request.url) else "ff3"
        return httpx.Response(200, content=data[key])
    return FactorSource(replace(rig.settings, factor_download_enabled=True), httpx.MockTransport(handler))


def test_factor_snapshot_has_coverage_units_provenance(rig):
    result = make_source(rig).fetch("unit", "2021-01", "2025-12")
    assert result["status"] == "AVAILABLE" and len(result["rows"]) == 66
    assert result["sha256"] == digest(result["rows"])
    assert result["units"] == "decimal"
    for source in result["sources"].values():
        assert (rig.settings.data_dir / source["storage_key"]).is_file()


@pytest.mark.parametrize("status", [301, 403, 429, 500])
def test_failed_download_does_not_create_fake_factors(rig, status):
    source = FactorSource(replace(rig.settings, factor_download_enabled=True), httpx.MockTransport(lambda request: httpx.Response(status, text="private")))
    result = source.fetch("unit", "2021-01", "2025-12")
    assert result["status"] == "UNAVAILABLE" and result["rows"] == {}
    assert "private" not in str(result)


def test_factors_must_cover_entire_window(rig):
    result = make_source(rig).fetch("unit", "2020-01", "2025-12")
    assert result["status"] == "UNAVAILABLE" and result["rows"] == {}


def test_factor_upload_requires_verified_analysis(rig):
    rig.studies.settings = replace(rig.settings, factor_download_enabled=True)
    created = rig.studies.create(rig.request, rig.paper, "paper.pdf", "factor-study-request")
    identity = created["id"]
    rig.pipeline.factors = make_source(rig)
    advance(rig, identity)
    result = rig.studies.result(identity)
    assert result["factor_status"]["status"] == "AVAILABLE"
    assert result["statistics"]["ARL.FF3.Status"] == "OK"
    assert len(rig.ai.calls) == 2
    assert rig.remote.count("backtests/create") == 1
