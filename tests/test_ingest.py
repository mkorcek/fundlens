import shutil
from pathlib import Path

import duckdb
import pytest

from fundlens.config import Config
from fundlens.ingest import RAW_TABLES, IngestError, count_data_lines, ingest_quarter

FIXTURES = Path(__file__).parent / "fixtures" / "nport_mini"
EXPECTED_ROWS = {
    "SUBMISSION": 2,
    "REGISTRANT": 2,
    "FUND_REPORTED_INFO": 2,
    "FUND_REPORTED_HOLDING": 3,
    "IDENTIFIERS": 3,
}


@pytest.fixture
def workspace(tmp_path: Path) -> tuple[Path, Path]:
    """A raw folder with the fixture TSVs, and a data folder holding the ticker map."""
    raw = tmp_path / "raw"
    shutil.copytree(FIXTURES, raw, ignore=shutil.ignore_patterns("*.json"))
    data = tmp_path / "data"
    (data / "reference").mkdir(parents=True)
    shutil.copy(FIXTURES / "company_tickers_mf.json", data / "reference")
    return raw, data


def _config(raw: Path, data: Path, quarter: str = "2026q3") -> Config:
    return Config(data_dir=data, quarter=quarter, raw_dir_override=raw)


def _counts(db: Path, quarter: str) -> dict[str, int]:
    with duckdb.connect(str(db), read_only=True) as con:
        return {
            t: con.execute(
                f"select count(*) from bronze.{t} where dataset_quarter = ?", [quarter]
            ).fetchone()[0]
            for t in RAW_TABLES
        }


def test_loads_every_table_with_lineage(workspace: tuple[Path, Path]) -> None:
    raw, data = workspace
    result = ingest_quarter(_config(raw, data))

    assert {t.table: t.rows for t in result.tables} == EXPECTED_ROWS
    assert all(t.rows == t.file_lines for t in result.tables)
    assert _counts(data / "nport.duckdb", "2026q3") == EXPECTED_ROWS
    with duckdb.connect(str(data / "nport.duckdb"), read_only=True) as con:
        row = con.execute(
            "select ISSUER_NAME, ISSUER_LEI, source_file, loaded_at is not null "
            "from bronze.FUND_REPORTED_HOLDING where HOLDING_ID = '1'"
        ).fetchone()
    # The apostrophe survives (no quoting) and N/A stays text in bronze.
    assert row == ("Moody's Corp", "549300GCEDD8YCF5WU84", "FUND_REPORTED_HOLDING.tsv", True)


def test_raw_keeps_values_as_text(workspace: tuple[Path, Path]) -> None:
    raw, data = workspace
    ingest_quarter(_config(raw, data))
    with duckdb.connect(str(data / "nport.duckdb"), read_only=True) as con:
        types = {
            r[0]
            for r in con.execute(
                "select data_type from information_schema.columns "
                "where table_schema = 'bronze' and column_name not in ('loaded_at')"
            ).fetchall()
        }
        na = con.execute(
            "select ISSUER_LEI from bronze.FUND_REPORTED_HOLDING where HOLDING_ID = '3'"
        ).fetchone()[0]
    assert types == {"VARCHAR"}
    assert na == "N/A"


def test_rerun_replaces_the_quarter(workspace: tuple[Path, Path]) -> None:
    raw, data = workspace
    ingest_quarter(_config(raw, data))
    ingest_quarter(_config(raw, data))
    assert _counts(data / "nport.duckdb", "2026q3") == EXPECTED_ROWS


def test_other_quarters_are_left_alone(workspace: tuple[Path, Path]) -> None:
    raw, data = workspace
    ingest_quarter(_config(raw, data, "2026q2"))
    ingest_quarter(_config(raw, data, "2026q3"))
    ingest_quarter(_config(raw, data, "2026q3"))
    assert _counts(data / "nport.duckdb", "2026q2") == EXPECTED_ROWS
    assert _counts(data / "nport.duckdb", "2026q3") == EXPECTED_ROWS


def test_ticker_map_loaded_and_normalised(workspace: tuple[Path, Path]) -> None:
    raw, data = workspace
    result = ingest_quarter(_config(raw, data))
    assert result.ticker_rows == 2
    with duckdb.connect(str(data / "nport.duckdb"), read_only=True) as con:
        rows = con.execute(
            "select ticker, class_id, series_id, cik from ref.fund_tickers order by ticker"
        ).fetchall()
    assert rows == [
        ("EXMP", "C000000001", "S000000001", "0000000101"),
        ("EXMX", "C000000002", "S000000001", "0000000101"),
    ]


def test_ticker_map_keeps_one_snapshot_per_quarter(workspace: tuple[Path, Path]) -> None:
    raw, data = workspace
    ingest_quarter(_config(raw, data, "2026q2"))
    ticker_map = data / "reference" / "company_tickers_mf.json"
    ticker_map.write_text(ticker_map.read_text().replace("EXMX", "EXMY"))  # the SEC's list moves on
    ingest_quarter(_config(raw, data, "2026q3"))
    ingest_quarter(_config(raw, data, "2026q3"))  # a re-run replaces only its own snapshot
    with duckdb.connect(str(data / "nport.duckdb"), read_only=True) as con:
        rows = con.execute(
            "select dataset_quarter, ticker from ref.fund_tickers order by 1, 2"
        ).fetchall()
    assert rows == [("2026q2", "EXMP"), ("2026q2", "EXMX"), ("2026q3", "EXMP"), ("2026q3", "EXMY")]


def test_missing_ticker_map_is_reported_not_fatal(workspace: tuple[Path, Path]) -> None:
    raw, data = workspace
    (data / "reference" / "company_tickers_mf.json").unlink()
    result = ingest_quarter(_config(raw, data))
    assert result.ticker_rows is None
    assert _counts(data / "nport.duckdb", "2026q3") == EXPECTED_ROWS


def test_header_drift_stops_the_load(workspace: tuple[Path, Path]) -> None:
    raw, data = workspace
    ingest_quarter(_config(raw, data, "2026q2"))
    path = raw / "IDENTIFIERS.tsv"
    lines = path.read_text().splitlines()
    lines[0] += "\tNEW_COLUMN"
    path.write_text("\n".join(line + ("\t" if i else "") for i, line in enumerate(lines)) + "\n")

    with pytest.raises(IngestError, match="NEW_COLUMN"):
        ingest_quarter(_config(raw, data, "2026q3"))
    # The earlier quarter is untouched.
    assert _counts(data / "nport.duckdb", "2026q2") == EXPECTED_ROWS


def test_missing_file_stops_the_load(workspace: tuple[Path, Path]) -> None:
    raw, data = workspace
    (raw / "REGISTRANT.tsv").unlink()
    with pytest.raises(IngestError, match="REGISTRANT"):
        ingest_quarter(_config(raw, data))


def test_count_data_lines(tmp_path: Path) -> None:
    with_newline = tmp_path / "a.tsv"
    with_newline.write_bytes(b"H\n1\n2\n")
    without_newline = tmp_path / "b.tsv"
    without_newline.write_bytes(b"H\n1\n2")
    header_only = tmp_path / "c.tsv"
    header_only.write_bytes(b"H\n")
    assert count_data_lines(with_newline) == 2
    assert count_data_lines(without_newline) == 2
    assert count_data_lines(header_only) == 0
