"""Golden values from PLAN.md, checked against the real 2026q3 gold layer.

These need the full data set, so they are skipped unless data/nport.duckdb holds a built 2026q3
(run `fundlens ingest` and `fundlens model` first). The first test checks the gold tables, the
others the engine with the demo portfolio.
"""

from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from fundlens.config import PROJECT_ROOT, Config
from fundlens.engine import LookThrough, look_through
from fundlens.resolve import read_portfolio

QUARTER = "2026q3"
NVDA = "549300S4KLFTLO7GSQ80"

# ticker: (series, accession, holding rows, sum of PERCENTAGE, NVIDIA weight, equity issuers)
GOLDEN = {
    "VOO": ("S000002839", "0000036405-26-000473", 520, "100.09", "7.5142", 503),
    "QQQ": ("S000101292", "0001067839-26-000030", 105, "100.28", "7.5968", 101),
    "VUG": ("S000002842", "0000036405-26-000474", 152, "100.27", "12.6294", 145),
    "VTI": ("S000002848", "0000036405-26-000480", 3546, "100.47", "6.3554", 3479),
}


def _connect() -> duckdb.DuckDBPyConnection:
    path = Config().database_path
    if not path.exists():
        pytest.skip("no data/nport.duckdb")
    con = duckdb.connect(str(path), read_only=True)
    built = con.execute(
        "select count(*) from information_schema.tables "
        "where table_schema = 'gold' and table_name = 'fund_issuer_weight'"
    ).fetchone()[0]
    if (
        not built
        or not con.execute(
            "select count(*) from gold.latest_filing where dataset_quarter = ?", [QUARTER]
        ).fetchone()[0]
    ):
        con.close()
        pytest.skip(f"gold layer not built for {QUARTER}")
    return con


@pytest.fixture(scope="module")
def con():
    # yield hands the connection to the tests and closes it after the last one (like using/Dispose)
    connection = _connect()
    yield connection
    connection.close()


@pytest.mark.parametrize("ticker", GOLDEN)
def test_golden_fund(con: duckdb.DuckDBPyConnection, ticker: str) -> None:
    series, accession, rows, pct_sum, nvda, issuers = GOLDEN[ticker]
    (found,) = con.execute(
        "select f.series_id, f.accession_number from ref.fund_tickers t "
        "join gold.latest_filing f on f.series_id = t.series_id and f.dataset_quarter = ? "
        "where t.ticker = ?",
        [QUARTER, ticker],
    ).fetchall()
    assert found == (series, accession)
    total_rows, total_pct, nvda_pct, equity_issuers = con.execute(
        "select sum(holding_rows), sum(weight_pct), "
        "sum(case when issuer_key = ? and asset_bucket = 'equity' then weight_pct end), "
        "count(distinct case when asset_bucket = 'equity' then issuer_key end) "
        "from gold.fund_issuer_weight where dataset_quarter = ? and series_id = ?",
        [NVDA, QUARTER, series],
    ).fetchone()
    assert total_rows == rows
    assert round(total_pct, 2) == Decimal(pct_sum)
    assert abs(nvda_pct - Decimal(nvda)) < Decimal("0.0001")
    assert equity_issuers == issuers


# PLAN.md values (prototype). Overlap % must match within 0.1 point. The shared-company counts
# differ for two pairs, explained in DECISIONS.md #11: Baker Hughes stays split under the 90 %
# crosswalk rule (both pairs -1), and QQQ-VTI's 92 could not be reproduced under any rule set.
TOP5 = [
    ("NVIDIA", "1637.25"),
    ("APPLE", "1459.89"),
    ("ALPHABET", "1310.51"),
    ("MICROSOFT", "952.03"),
    ("AMAZON", "760.79"),
]
NVDA_BY_FUND = {"VOO": "751.42", "QQQ": "379.84", "VUG": "378.88", "VTI": "127.11"}
OVERLAP = {  # pair: (PLAN %, PLAN shared, our shared)
    ("VOO", "VTI"): ("88.1", 501, 501),
    ("QQQ", "VUG"): ("59.2", 55, 55),
    ("VOO", "VUG"): ("57.5", 121, 121),
    ("QQQ", "VOO"): ("54.5", 87, 86),
    ("VTI", "VUG"): ("52.2", 145, 145),
    ("QQQ", "VTI"): ("48.2", 92, 90),
}
CENT = Decimal("0.01")


@pytest.fixture(scope="module")
def demo(con: duckdb.DuckDBPyConnection) -> LookThrough:
    portfolio = read_portfolio(PROJECT_ROOT / "portfolios" / "demo.csv")
    return look_through(Path(Config().database_path), portfolio, QUARTER)


def test_golden_exposure(demo: LookThrough) -> None:
    assert demo.total_usd == Decimal(20000)
    assert len(demo.issuers) >= len(TOP5)
    for issuer, (name, usd) in zip(demo.issuers, TOP5, strict=False):  # first 5 issuers only
        assert issuer.issuer_name.upper().startswith(name), issuer.issuer_name
        assert issuer.usd.quantize(CENT) == Decimal(usd), name
    nvda = demo.issuers[0]
    assert nvda.issuer_key == NVDA
    assert nvda.pct_of_portfolio.quantize(CENT) == Decimal("8.19")
    assert {t: v.quantize(CENT) for t, v in nvda.by_fund.items()} == {
        t: Decimal(v) for t, v in NVDA_BY_FUND.items()
    }
    assert not demo.findings


def test_golden_overlap(demo: LookThrough) -> None:
    got = {(o.fund_a, o.fund_b): o for o in demo.overlaps}
    assert set(got) == set(OVERLAP)
    for pair, (pct, _, shared) in OVERLAP.items():
        assert abs(got[pair].overlap_pct - Decimal(pct)) <= Decimal("0.1"), pair
        assert got[pair].shared_count == shared, pair
