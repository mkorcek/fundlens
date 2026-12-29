"""The published data file: same results as the full database, and no CUSIP or ISIN in it."""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from fundlens import export
from fundlens.backend import DuckDBBackend
from fundlens.config import Config
from fundlens.engine import UNNAMED, look_through
from fundlens.export import (
    ExportError,
    codes_left,
    is_cusip,
    is_isin,
    public_companies,
    without_codes,
    write_export,
)
from fundlens.ingest import ingest_quarter
from fundlens.resolve import read_portfolio
from fundlens.transform import build_quarter
from tests.test_transform import FILINGS, HOLDINGS, IDS, _write_quarter

FIXTURE = Path(__file__).parent / "fixtures" / "nport_mini"
DEMO = Path(__file__).parents[1] / "portfolios" / "demo.csv"
REAL = Config()  # data/nport.duckdb, on a machine that has loaded the quarter

# Made-up codes with a correct check digit; no real security.
CUSIP, ISIN = "00000AAA5", "ZZ0000000008"


def test_the_made_up_codes_and_their_neighbours() -> None:
    assert is_cusip(CUSIP) and not is_cusip("00000AAA6") and not is_cusip("00000AAA")
    assert is_isin(ISIN) and not is_isin("ZZ0000000009") and not is_isin("ZZ000000000")


def test_codes_are_hidden_and_names_kept() -> None:
    assert without_codes(f"{CUSIP} REPO 4.16%") == "(code) REPO 4.16%"
    assert without_codes(f"Note ({ISIN.lower()})") == "Note ((code))"
    assert without_codes(CUSIP) == UNNAMED
    for name in ("NVIDIA Corp", "3M Co", "S&P 500 E-mini 2026", "BERKSHIRE"):
        assert without_codes(name) == name


def test_public_keys_stay_apart_and_hold_no_prefix() -> None:
    lei = "5493001KJTIIGC8Y1R12"
    rows = public_companies(
        [
            (lei, "Zeta"),
            ("CUSIP6:00000A", "Same Name"),
            ("CUSIP6:00000B", "Same Name"),
            (f"NAME:{CUSIP}", CUSIP),
            ("NAME:3M CO", "3M Co"),
        ]
    )
    public = {key: new for key, new, _ in rows}
    assert public[lei] == lei and public["NAME:3M CO"] == "NAME:3M CO"
    assert public["CUSIP6:00000A"].startswith("CUSIP6:#")
    assert len(set(public.values())) == len(rows)
    assert not any("00000" in new or "00000" in name for _, new, name in rows)


@pytest.fixture
def mini(tmp_path: Path) -> Config:
    _write_quarter(tmp_path / "raw", FILINGS, HOLDINGS, IDS)
    config = Config(data_dir=tmp_path / "data", raw_dir_override=tmp_path / "raw")
    config.reference_dir.mkdir(parents=True)
    ticker_map = (FIXTURE / "company_tickers_mf.json").read_bytes()
    config.ticker_map_path.write_bytes(ticker_map)
    ingest_quarter(config)
    build_quarter(config)
    return config


def test_export_of_a_loaded_quarter(mini: Config, tmp_path: Path) -> None:
    output = tmp_path / "out" / "fundlens.duckdb"
    with DuckDBBackend(mini.database_path).session() as session:
        result = write_export(replace(mini, quarter="2020q1"), session, output)
    assert result.quarter == "2026q3"  # the newest built quarter, whatever the config says
    assert [p.name for p in output.parent.iterdir()] == ["fundlens.duckdb"]  # no work files left
    assert codes_left(output) == []
    with duckdb.connect(str(output), read_only=True) as con:
        tables = con.sql("select schema_name || '.' || table_name from duckdb_tables()").fetchall()
        assert {t for (t,) in tables} == {
            "ref.fund_tickers",
            "gold.latest_filing",
            "gold.fund_issuer_weight",
            "gold.cusip6_conflict",
            "app.lineage_page",
        }
        ((page,),) = con.sql("select html from app.lineage_page").fetchall()
        assert page.lower().startswith("<!doctype html>")


def test_a_code_that_slips_through_stops_the_export(
    mini: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        export, "public_companies", lambda rows: [(key, key, name) for key, name in rows]
    )
    output = tmp_path / "out" / "fundlens.duckdb"
    with (
        DuckDBBackend(mini.database_path).session() as session,
        pytest.raises(ExportError, match="CUSIP"),
    ):
        write_export(mini, session, output)
    assert not output.exists()


@pytest.mark.skipif(not REAL.database_path.exists(), reason="needs the built 2026q3 database")
def test_real_export_gives_the_same_look_through(tmp_path: Path) -> None:
    output = tmp_path / "fundlens.duckdb"
    with DuckDBBackend(REAL.database_path).session() as session:
        write_export(REAL, session, output, "2026q3")
    portfolio = read_portfolio(DEMO)
    full = look_through(REAL.database_path, portfolio, "2026q3")
    small = look_through(output, portfolio, "2026q3")

    def companies(result) -> list[tuple[str, Decimal, dict]]:
        return sorted(((x.issuer_name, x.usd, x.by_fund) for x in result.issuers), key=str)

    # Keys without an LEI are renumbered, so companies with equal amounts may swap places.
    assert companies(small) == companies(full)
    assert small.funds == full.funds
    assert small.buckets == full.buckets
    assert small.key_conflicts == full.key_conflicts
    assert [(o.fund_a, o.fund_b, o.overlap_pct, o.shared_count) for o in small.overlaps] == [
        (o.fund_a, o.fund_b, o.overlap_pct, o.shared_count) for o in full.overlaps
    ]
    # The strictest check: against every code in the data itself, not only by check digit.
    with duckdb.connect(str(REAL.database_path), read_only=True) as con:
        con.execute(f"attach '{output}' as small (read_only)")
        found = con.execute(
            "with word as (select distinct unnest(regexp_extract_all(upper(t), '[0-9A-Z]+')) as w "
            "  from (select distinct issuer_name || ' ' || issuer_key as t "
            "        from small.gold.fund_issuer_weight)), "
            "code as (select issuer_cusip as c from silver.holding where issuer_cusip is not null "
            "  union select isin from silver.holding where length(isin) = 12) "
            "select w from word join code on c = w where regexp_matches(w, '[0-9]')"
        ).fetchall()
    assert found == []
