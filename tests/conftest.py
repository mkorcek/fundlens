"""Shared fixtures."""

from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from fundlens.engine import LookThrough, look_through
from fundlens.resolve import Position

# The engine on a hand-built gold layer of two funds, with every number worked out by hand.
#
# AAA ($1,000, as of 30 Jun): equity X 50 %, Y 30 %; cash 10 %; derivative 1 %; other 9.5 %.
# BBB ($3,000, as of 31 Jan): equity X 20 %, W 60 %; cash 17 %.  -> sums to 97 %, and stale.
# UNK ($500) is not in the ticker map; NOF ($500) has a series but no filing. Total $5,000.

WEIGHTS = [  # series, issuer_key, issuer_name, bucket, weight %
    ("S1", "X", "X Corp", "equity", "50"),
    ("S1", "Y", "Y & Sons <Ltd>", "equity", "30"),
    ("S1", "NAME:MMF", "Money fund", "cash", "10"),
    ("S1", "NAME:FUT", "Future", "derivative", "1"),
    ("S1", "CUSIP6:999999", "Bond", "other", "9.5"),
    ("S2", "X", "X Corp", "equity", "20"),
    ("S2", "W", "W Corp", "equity", "60"),
    ("S2", "NAME:MMF", "Money fund", "cash", "17"),
]


@pytest.fixture(scope="session")
def two_funds_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("engine") / "nport.duckdb"
    with duckdb.connect(str(path)) as con:
        con.execute("create schema gold; create schema ref")
        con.execute(
            "create table ref.fund_tickers "
            "(ticker varchar, series_id varchar, dataset_quarter varchar)"
        )
        # AAA's 2026q2 snapshot row points elsewhere: the 2026q3 look-through must not use it.
        con.execute(
            "insert into ref.fund_tickers values ('AAA','S1','2026q3'), ('BBB','S2','2026q3'), "
            "('NOF','S3','2026q3'), ('AAA','S9','2026q2')"
        )
        con.execute(
            "create table gold.latest_filing (dataset_quarter varchar, series_id varchar, "
            "accession_number varchar, series_name varchar, cik varchar, sub_type varchar, "
            "report_date date, net_assets decimal(28, 12))"
        )
        con.execute(
            "insert into gold.latest_filing values "
            "('2026q3', 'S1', 'acc-1', 'Fund A', '0000000001', 'NPORT-P', '2026-06-30', 100), "
            "('2026q3', 'S2', 'acc-2', 'Fund B', '0000000002', 'NPORT-P', '2026-01-31', 200)"
        )
        con.execute(
            "create table gold.fund_issuer_weight (dataset_quarter varchar, series_id varchar, "
            "issuer_key varchar, issuer_name varchar, asset_bucket varchar, "
            "weight_pct decimal(18, 12), holding_rows bigint)"
        )
        con.executemany(
            "insert into gold.fund_issuer_weight values ('2026q3', ?, ?, ?, ?, ?, 1)", WEIGHTS
        )
        con.execute(
            "create table gold.cusip6_conflict as select '2026q3' as dataset_quarter, "
            "'999999' as cusip6, 2 as lei_count, 10 as prefix_rows, 'L1' as top_lei, "
            "6 as top_lei_rows, null as lei"
        )
    return path


@pytest.fixture(scope="session")
def two_funds(two_funds_db: Path) -> LookThrough:
    portfolio = [
        Position("AAA", Decimal("1000.00")),
        Position("BBB", Decimal("3000.00")),
        Position("UNK", Decimal("500.00")),
        Position("NOF", Decimal("500.00")),
    ]
    return look_through(two_funds_db, portfolio, "2026q3")
