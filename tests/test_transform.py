"""Silver and gold models on a tiny hand-made quarter.

Each test writes only the rows it needs; _write_quarter fills the other columns with blanks, so the
tables below read like the cases in PLAN.md Phase 3.
"""

import shutil
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from fundlens.config import Config
from fundlens.ingest import ingest_quarter
from fundlens.transform import TransformError, build_quarter, load_models

HEADERS = {
    "SUBMISSION": [
        "ACCESSION_NUMBER", "FILING_DATE", "SUB_TYPE", "REPORT_ENDING_PERIOD", "REPORT_DATE",
    ],
    "REGISTRANT": ["ACCESSION_NUMBER", "CIK", "REGISTRANT_NAME"],
    "FUND_REPORTED_INFO": [
        "ACCESSION_NUMBER", "SERIES_NAME", "SERIES_ID", "SERIES_LEI", "TOTAL_ASSETS", "NET_ASSETS",
    ],
    "FUND_REPORTED_HOLDING": [
        "ACCESSION_NUMBER", "HOLDING_ID", "ISSUER_NAME", "ISSUER_LEI", "ISSUER_TITLE",
        "ISSUER_CUSIP", "BALANCE", "UNIT", "CURRENCY_CODE", "CURRENCY_VALUE", "EXCHANGE_RATE",
        "PERCENTAGE", "PAYOFF_PROFILE", "ASSET_CAT", "ISSUER_TYPE", "INVESTMENT_COUNTRY",
        "DERIVATIVE_CAT",
    ],
    "IDENTIFIERS": ["HOLDING_ID", "IDENTIFIERS_ID", "IDENTIFIER_ISIN", "IDENTIFIER_TICKER"],
}  # fmt: skip

NVDA = "549300S4KLFTLO7GSQ80"
GOOG = "5493006MHB84DD0ZWV18"


def _filing(acc: str, series: str, report: str, filed: str, sub_type: str = "NPORT-P") -> dict:
    """One filing: rows for SUBMISSION, REGISTRANT and FUND_REPORTED_INFO."""
    return {
        "SUBMISSION": {"ACCESSION_NUMBER": acc, "FILING_DATE": filed, "SUB_TYPE": sub_type,
                       "REPORT_ENDING_PERIOD": "31-DEC-2026", "REPORT_DATE": report},
        "REGISTRANT": {"ACCESSION_NUMBER": acc, "CIK": "0000000101",
                       "REGISTRANT_NAME": "Example Trust"},
        "FUND_REPORTED_INFO": {"ACCESSION_NUMBER": acc, "SERIES_NAME": f"Fund {series}",
                               "SERIES_ID": series, "TOTAL_ASSETS": "1000.5",
                               "NET_ASSETS": "1000.25"},
    }  # fmt: skip


def _holding(acc: str, hid: str, name: str, lei: str, cusip: str, pct: str, **extra: str) -> dict:
    row = {
        "ACCESSION_NUMBER": acc,
        "HOLDING_ID": hid,
        "ISSUER_NAME": name,
        "ISSUER_LEI": lei,
        "ISSUER_CUSIP": cusip,
        "BALANCE": "10",
        "CURRENCY_VALUE": "100.5",
        "EXCHANGE_RATE": "1",
        "PERCENTAGE": pct,
        "PAYOFF_PROFILE": "Long",
        "ASSET_CAT": "EC",
    }
    row.update(extra)
    return row


def _write_quarter(raw: Path, filings: list[dict], holdings: list[dict], ids: list[dict]) -> None:
    rows: dict[str, list[dict]] = {t: [] for t in HEADERS}
    for f in filings:
        for table, row in f.items():
            rows[table].append(row)
    rows["FUND_REPORTED_HOLDING"] = holdings
    rows["IDENTIFIERS"] = ids
    raw.mkdir(parents=True, exist_ok=True)
    for table, header in HEADERS.items():
        lines = ["\t".join(header)] + ["\t".join(r.get(c, "") for c in header) for r in rows[table]]
        (raw / f"{table}.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")


# Series S1: an original and an amendment for June, and an older March filing.
# Series S2: one filing, keyed through the crosswalk. Series S3: two filings tied on every date.
FILINGS = [
    _filing("0000000001-26-000001", "S000000001", "30-JUN-2026", "28-AUG-2026"),
    _filing("0000000001-26-000002", "S000000001", "30-JUN-2026", "29-AUG-2026", "NPORT-P/A"),
    _filing("0000000001-26-000003", "S000000001", "31-MAR-2026", "30-SEP-2026", "NPORT-P/A"),
    _filing("0000000002-26-000001", "S000000002", "31-MAY-2026", "20-JUL-2026"),
    _filing("0000000003-26-000001", "S000000003", "30-JUN-2026", "25-AUG-2026"),
    _filing("0000000003-26-000002", "S000000003", "30-JUN-2026", "25-AUG-2026"),
    _filing("0000000009-26-000001", "", "30-JUN-2026", "25-AUG-2026"),
    _filing("0000000009-26-000002", "S000000000", "30-JUN-2026", "25-AUG-2026"),
]
S1, S2 = "0000000001-26-000002", "0000000002-26-000001"
HOLDINGS = [
    # S1, the chosen amendment
    _holding(S1, "1", "NVIDIA Corp", NVDA, "67066G104", "40"),
    _holding(S1, "2", "Alphabet Inc Class A", GOOG, "02079K305", "10"),
    _holding(S1, "3", "Alphabet Inc Class C", GOOG, "02079K107", "15"),
    _holding(S1, "4", "Tiny Co", "N/A", "N/A", "1", ASSET_CAT="EP"),
    _holding(S1, "5", "Placeholder Co", "", "000000000", "2"),
    _holding(S1, "6", "S&P 500 future", "N/A", "N/A", "0.5", PAYOFF_PROFILE="N/A",
             ASSET_CAT="DE", DERIVATIVE_CAT="FUT"),
    _holding(S1, "7", "Some warrant", "N/A", "123456111", "0.1", ASSET_CAT="EC",
             DERIVATIVE_CAT="WAR"),
    _holding(S1, "8", "Money market", "N/A", "999999999", "3", PAYOFF_PROFILE="", ASSET_CAT="STIV"),
    _holding(S1, "9", "Shorted Co", "N/A", "222222105", "-1", PAYOFF_PROFILE="Short"),
    # Crosswalk evidence: prefix 333333 has one LEI on 9 rows and another on 1 (90 %),
    # prefix 444444 has two LEIs at 50 % each.
    *[_holding(S1, f"1{i}", "Dominant Co", "DOMINANT000000000001", "333333100", "0.1")
      for i in range(9)],
    _holding(S1, "19", "Dominant Co", "MINORITY000000000002", "333333100", "0.1"),
    _holding(S1, "20", "Split Trust A", "SPLITA00000000000001", "444444100", "0.1"),
    _holding(S1, "21", "Split Trust B", "SPLITB00000000000002", "444444200", "0.1"),
    # S2: no LEIs; NVIDIA merges through CUSIP-6, the others fall back.
    _holding(S2, "31", "NVIDIA Corp.", "N/A", "67066G104", "50"),
    _holding(S2, "32", "Dominant Co", "N/A", "333333100", "20"),
    _holding(S2, "33", "Split Trust", "N/A", "444444300", "20"),
    _holding(S2, "34", "Unlisted Co", "N/A", "N/A", "10"),
    # Holdings of filings that are not chosen
    _holding("0000000001-26-000001", "41", "NVIDIA Corp", NVDA, "67066G104", "99"),
]  # fmt: skip
IDS = [
    {"HOLDING_ID": "1", "IDENTIFIERS_ID": "1", "IDENTIFIER_ISIN": "US67066G1040"},
    {"HOLDING_ID": "1", "IDENTIFIERS_ID": "2", "IDENTIFIER_TICKER": "NVDA"},
    {"HOLDING_ID": "1", "IDENTIFIERS_ID": "3", "IDENTIFIER_ISIN": "N/A"},
    {"HOLDING_ID": "31", "IDENTIFIERS_ID": "4", "IDENTIFIER_ISIN": "US67066G1040"},
]


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Config:
    root = tmp_path_factory.mktemp("quarter")
    _write_quarter(root / "raw", FILINGS, HOLDINGS, IDS)
    config = Config(data_dir=root / "data", quarter="2026q3", raw_dir_override=root / "raw")
    ingest_quarter(config)
    build_quarter(config)
    return config


def _rows(config: Config, sql: str, params: list | None = None) -> list[tuple]:
    with duckdb.connect(str(config.database_path), read_only=True) as con:
        return con.execute(sql, params or []).fetchall()


def test_models_are_found_in_layer_order() -> None:
    tables = [m.table for m in load_models()]
    assert tables[:3] == ["silver.filing", "silver.holding", "silver.cusip6_crosswalk"]
    assert tables.index("gold.fund_issuer_weight") > tables.index("gold.fund_holding")


def test_silver_types_and_cleans(built: Config) -> None:
    (row,) = _rows(
        built,
        "select report_date, is_amendment, net_assets from silver.filing "
        "where accession_number = ?",
        [S1],
    )
    assert str(row[0]) == "2026-06-30" and row[1] is True and row[2] == Decimal("1000.25")
    placeholder = _rows(
        built, "select series_id from silver.filing where accession_number = '0000000009-26-000002'"
    )
    assert placeholder == [(None,)]
    holdings = dict(
        _rows(built, "select holding_id, (issuer_lei, issuer_cusip, payoff_profile) "
              "from silver.holding where holding_id in ('4', '5', '6')")
    )  # fmt: skip
    assert holdings["4"] == (None, None, "Long")
    assert holdings["5"] == (None, None, "Long")  # placeholder CUSIP counts as missing
    assert holdings["6"] == (None, None, None)  # N/A payoff becomes NULL


def test_identifiers_are_pivoted_to_one_row_per_holding(built: Config) -> None:
    rows = _rows(built, "select isin, ticker from silver.holding where holding_id = '1'")
    assert rows == [("US67066G1040", "NVDA")]
    total = _rows(built, "select count(*) from silver.holding")[0][0]
    assert total == len(HOLDINGS)


def test_filing_choice(built: Config) -> None:
    chosen = dict(_rows(built, "select series_id, accession_number from gold.latest_filing"))
    assert chosen == {
        "S000000001": S1,  # amendment beats original on the same report date, March is older
        "S000000002": S2,
        "S000000003": "0000000003-26-000002",  # full tie: highest accession number
    }  # blank and placeholder series are left out


def test_crosswalk_lends_only_unambiguous_leis(built: Config) -> None:
    lend = dict(_rows(built, "select cusip6, lei from silver.cusip6_crosswalk"))
    assert lend["67066G"] == NVDA
    assert lend["333333"] == "DOMINANT000000000001"  # 9 of 10 rows: exactly 90 %
    assert lend["444444"] is None  # 50/50: ambiguous


def test_issuer_keys(built: Config) -> None:
    keys = dict(
        _rows(built, "select holding_id, (issuer_key, issuer_key_source) from gold.fund_holding")
    )
    assert keys["2"] == keys["3"] == (GOOG, "LEI")  # Alphabet A and C merge
    assert keys["31"] == (NVDA, "CUSIP6_LEI")  # NVIDIA without LEI merges through CUSIP-6
    assert keys["32"] == ("DOMINANT000000000001", "CUSIP6_LEI")
    assert keys["33"] == ("CUSIP6:444444", "CUSIP6")
    assert keys["34"] == ("NAME:UNLISTED CO", "NAME")  # only when both LEI and CUSIP are missing
    assert keys["5"] == ("NAME:PLACEHOLDER CO", "NAME")
    assert "41" not in keys  # holdings of filings that were not chosen stay out


def test_asset_buckets(built: Config) -> None:
    buckets = dict(_rows(built, "select holding_id, asset_bucket from gold.fund_holding"))
    assert buckets["1"] == buckets["4"] == "equity"
    assert buckets["6"] == buckets["7"] == "derivative"  # warrant filed as EC is a derivative
    assert buckets["8"] == "cash"
    assert buckets["9"] == "other"  # short equity is not exposure


def test_fund_issuer_weight(built: Config) -> None:
    rows = _rows(
        built,
        "select issuer_name, weight_pct, holding_rows from gold.fund_issuer_weight "
        "where series_id = 'S000000001' and issuer_key = ? and asset_bucket = 'equity'",
        [GOOG],
    )
    assert rows == [("Alphabet Inc Class A", Decimal("25"), 2)]
    nvda = _rows(
        built,
        "select series_id, weight_pct, as_of_date::varchar from gold.fund_issuer_weight "
        "where issuer_key = ? order by series_id",
        [NVDA],
    )
    assert nvda == [("S000000001", Decimal("40"), "2026-06-30"),
                    ("S000000002", Decimal("50"), "2026-05-31")]  # fmt: skip
    name = _rows(built, "select issuer_name from gold.issuer where issuer_key = ?", [NVDA])
    assert name == [("NVIDIA Corp",)]  # tie between two spellings: alphabetical


def test_rebuild_is_idempotent(built: Config, tmp_path: Path) -> None:
    copy = Config(data_dir=tmp_path, quarter="2026q3", raw_dir_override=built.raw_dir)
    shutil.copy(built.database_path, copy.database_path)
    before = _rows(copy, "select count(*) from gold.fund_issuer_weight")
    build_quarter(copy)
    assert _rows(copy, "select count(*) from gold.fund_issuer_weight") == before


def test_quarter_without_bronze_rows_fails(built: Config, tmp_path: Path) -> None:
    other = Config(data_dir=tmp_path, quarter="2026q2")
    shutil.copy(built.database_path, other.database_path)
    with pytest.raises(TransformError, match="no rows for 2026q2"):
        build_quarter(other)
