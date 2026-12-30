import re
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from fundlens.engine import KeyConflict, LookThrough
from fundlens.report import REPORTS, amount, edgar_url, pct, usd, write_reports


def test_number_formats() -> None:
    assert usd(Decimal("1637.254")) == "1,637.25 USD"
    assert usd(Decimal("-41.03")) == "-41.03 USD"
    assert usd(Decimal("-0.001")) == "0.00 USD"  # no "-0.00"
    assert usd(Decimal("1671231561960.4"), cents=False) == "1,671,231,561,960 USD"
    assert amount(Decimal("-1637.254")) == "-1,637.25"  # for tables: the header has the currency
    assert pct(Decimal("8.18625")) == "8.19%"
    assert pct(Decimal("-0.0019")) == "0.00%"
    assert pct(88.16, 1) == "88.2%"


def test_edgar_url() -> None:
    assert edgar_url("0000036405", "0000036405-26-000473") == (
        "https://www.sec.gov/Archives/edgar/data/36405/000003640526000473/"
    )


def test_reports_are_written_self_contained_and_escaped(
    two_funds: LookThrough, tmp_path: Path
) -> None:
    written = write_reports(two_funds, tmp_path, tmp_path / "lineage_columns.html")
    assert [p.name for p in written] == [f"{name}.html" for name in REPORTS]
    pages = {p.stem: p.read_text() for p in written}
    for name, html in pages.items():
        assert "All amounts in USD" in html, name
        assert not re.search(r"\$\s*[0-9]", html), name  # the currency is not on every number
        # nothing is loaded from elsewhere: no external scripts, styles, images or fonts
        assert not re.search(r"<(script|link|img)[^>]+(src|href)=", html), name
        assert "url(" not in html, name
        assert "30 Jun 2026" in html and "31 Jan 2026" in html, name  # as-of dates on every page
        assert (
            '<a href="lineage_columns.html" target="_blank">How these numbers are calculated</a>'
            in html
        ), name
        assert 'href="lineage.html"' not in html and ">Lineage<" not in html, name  # no menu tab
    assert "Your portfolio" in pages["index"] and "Your portfolio" not in pages["exposure"]
    exposure = pages["exposure"]
    assert "Y &amp; Sons &lt;Ltd&gt;" in exposure and "<Ltd>" not in exposure
    assert ">1,100.00<" in exposure and "22.00%" in exposure  # X Corp
    assert ">-" not in exposure.split("Net other assets", 1)[1].split("</tr>", 1)[0]  # +85
    overlap = pages["overlap"]
    assert "20.0%" in overlap and "1 shared" in overlap
    quality = pages["data_quality"]
    assert "UNK is not in the SEC ticker map" in quality
    assert "series S3 has no N-PORT filing" in quality
    assert "holdings sum to 97.00 %" in quality
    assert "https://www.sec.gov/Archives/edgar/data/1/acc1/" in quality


def test_overview_page_starts_with_the_portfolio(two_funds: LookThrough, tmp_path: Path) -> None:
    overview = write_reports(two_funds, tmp_path)[0].read_text()
    table = overview.split("Your portfolio", 1)[1].split("</table>", 1)[0]
    rows = {r.split("<b>", 1)[1].split("</b>", 1)[0]: r for r in table.split("<tr>")[2:]}
    assert list(rows) == ["AAA", "BBB", "UNK", "NOF", "Total"]  # in the CSV's order
    assert "Fund A" in rows["AAA"] and ">1,000.00<" in rows["AAA"] and "20.00%" in rows["AAA"]
    assert "30 Jun 2026" in rows["AAA"] and "looked through" in rows["AAA"]
    assert "not in FundLens yet" in rows["UNK"] and "no filing this quarter" in rows["NOF"]
    assert ">5,000.00<" in rows["Total"] and "4 funds" in rows["Total"]


def test_reports_are_light_unless_the_app_asks_for_dark(
    two_funds: LookThrough, tmp_path: Path
) -> None:
    for path in write_reports(two_funds, tmp_path):
        html = path.read_text()
        assert '<html lang="en">' in html  # the app adds data-theme here; a download has none
        assert '@media screen { :root[data-theme="dark"]' in html


def test_reports_show_no_cusip_prefix(two_funds: LookThrough, tmp_path: Path) -> None:
    keyed = replace(two_funds.issuers[0], issuer_key="CUSIP6:123ABC")
    conflict = KeyConflict("Split Co", 2, 73.0, Decimal(20), "AAA, BBB")
    result = replace(two_funds, issuers=[keyed, *two_funds.issuers[1:]], key_conflicts=[conflict])
    pages = {p.stem: p.read_text() for p in write_reports(result, tmp_path)}
    assert not any("123ABC" in html for html in pages.values())
    assert "no LEI (CUSIP match)</td>" in pages["exposure"]
    row = pages["data_quality"].split("<td>Split Co</td>", 1)[1].split("</tr>", 1)[0]
    assert "73%" in row and ">20.00<" in row and "AAA, BBB" in row
