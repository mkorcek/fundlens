"""Databricks (prod) must give the same results as DuckDB (dev), table by table and to the cent.

Runs only with FUNDLENS_TEST_PROD=1, against the workspace in fundlens.local.yaml, after
`fundlens ingest --env prod` and `fundlens model --env prod`; dev needs data/nport.duckdb built.
"""

import os
from decimal import Decimal

import pytest

from fundlens.backend import backend_for
from fundlens.cli import parse_config
from fundlens.config import PROJECT_ROOT
from fundlens.engine import LookThrough, look_through
from fundlens.ingest import RAW_TABLES
from fundlens.resolve import read_portfolio
from fundlens.transform import load_models

pytestmark = pytest.mark.skipif(
    not os.environ.get("FUNDLENS_TEST_PROD"), reason="set FUNDLENS_TEST_PROD=1 to check Databricks"
)
QUARTER = "2026q3"
CENT = Decimal("0.01")
TABLES = [f"bronze.{t}" for t in RAW_TABLES] + [m.table for m in load_models()]


@pytest.fixture(scope="module")
def both():
    dev = parse_config(["--env", "dev"])
    if not dev.database_path.exists():
        pytest.skip("no data/nport.duckdb")
    with (
        backend_for(dev).session() as d,
        backend_for(parse_config(["--env", "prod"])).session() as p,
    ):
        yield d, p


def _count(session, table: str) -> int:
    sql = f"select count(*) from {table} where dataset_quarter = $quarter"
    return session.query(sql, {"quarter": QUARTER})[0][0]


@pytest.mark.parametrize("table", TABLES)
def test_row_counts_match(both, table: str) -> None:
    dev, prod = both
    assert _count(prod, table) == _count(dev, table)


def test_ticker_map_matches(both) -> None:
    dev, prod = both
    # The demo funds only: each engine's snapshot is the SEC list on the day it was downloaded,
    # and the SEC changes it between days, so the full lists may differ by a few tickers.
    sql = (
        "select ticker, class_id, series_id, cik from ref.fund_tickers "
        "where dataset_quarter = $quarter and ticker in ('VOO', 'QQQ', 'VUG', 'VTI') order by 1"
    )
    assert prod.query(sql, {"quarter": QUARTER}) == dev.query(sql, {"quarter": QUARTER})


def _cents(result: LookThrough) -> dict:
    return {
        "positions": [(p.ticker, p.status, p.series_id) for p in result.positions],
        "reference_date": str(result.reference_date),
        # In order: 03_exposure.sql sorts on the amount in cents: Databricks keeps only 6
        # places where a product would need more than 38 digits (Spark's decimal rule).
        "issuers": [(i.issuer_key, i.usd.quantize(CENT)) for i in result.issuers],
        "buckets": [(b.bucket, b.usd.quantize(CENT)) for b in result.buckets],
        "funds": [
            (f.ticker, f.holding_rows, f.percentage_sum, f.equity_issuers) for f in result.funds
        ],
        "overlaps": [
            (o.fund_a, o.fund_b, o.overlap_pct.quantize(CENT), o.shared_count)
            for o in result.overlaps
        ],
        "key_conflicts": len(result.key_conflicts),
        "findings": [(f.ticker, f.code) for f in result.findings],
    }


def test_demo_portfolio_matches_to_the_cent(both) -> None:
    dev, prod = both
    portfolio = read_portfolio(PROJECT_ROOT / "portfolios" / "demo.csv")
    prod_result, dev_result = (look_through(s, portfolio, QUARTER) for s in (prod, dev))
    got, want = _cents(prod_result), _cents(dev_result)
    for key in want:
        assert got[key] == want[key], key
    # Unrounded, the amounts differ by far less than a cent.
    dev_usd = {i.issuer_key: i.usd for i in dev_result.issuers}
    assert max(abs(i.usd - dev_usd[i.issuer_key]) for i in prod_result.issuers) < Decimal("0.0001")
