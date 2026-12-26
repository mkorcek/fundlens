"""The backend switch: DuckDB runs the SQL as written; Databricks gets it translated by sqlglot."""

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import sqlglot

from fundlens.backend import (
    BackendNotReady,
    DatabricksBackend,
    DatabricksSession,
    DuckDBBackend,
    backend_for,
    sql_literal,
)
from fundlens.cli import main, parse_config
from fundlens.databricks_pipeline import read_files_sql

SQL_DIR = Path(__file__).parents[1] / "sql"
# Every file the pipeline runs (profile queries only write the data profile and stay DuckDB).
PIPELINE_SQL = sorted(
    p for layer in ("silver", "gold", "engine") for p in (SQL_DIR / layer).glob("*.sql")
)


def test_backend_follows_the_env(tmp_path: Path) -> None:
    dev = backend_for(parse_config([], local_path=tmp_path / "absent.yaml"))
    prod = backend_for(parse_config(["--env", "prod"], local_path=tmp_path / "absent.yaml"))
    assert isinstance(dev, DuckDBBackend) and isinstance(prod, DatabricksBackend)
    assert prod.catalog == "fundlens"
    with pytest.raises(BackendNotReady):
        prod.connect()


def test_duckdb_runs_the_sql_as_written() -> None:
    sql = (SQL_DIR / "silver" / "01_filing.sql").read_text()
    assert DuckDBBackend(Path("x.duckdb")).prepare(sql) == sql


@pytest.mark.parametrize("path", PIPELINE_SQL, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_every_pipeline_file_translates_to_databricks(path: Path) -> None:
    out = DatabricksBackend("fundlens").prepare(path.read_text())
    sqlglot.parse_one(out, read="databricks")  # the result is valid Databricks SQL
    code = re.sub(r"/\*.*?\*/", "", out, flags=re.S)  # comments may still name DuckDB functions
    assert "$quarter" not in code and "strptime" not in code.lower()
    for table in sqlglot.parse_one(out, read="databricks").find_all(sqlglot.exp.Table):
        if table.db in ("bronze", "ref", "silver", "gold"):
            assert table.catalog == "fundlens", table.sql()


def test_translation_of_the_duckdb_only_parts() -> None:
    out = DatabricksBackend("fundlens").prepare((SQL_DIR / "silver" / "01_filing.sql").read_text())
    assert "TO_TIMESTAMP(s.REPORT_DATE, 'd-MMM-yyyy')" in out
    assert "fundlens.bronze.SUBMISSION" in out and ":quarter" in out


class FakeCursor:
    """Records statements instead of sending them to Databricks."""

    def __init__(self, log: list) -> None:
        self.log, self.description = log, None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, params=None):
        self.log.append((sql, params))

    def fetchall(self):
        return []


class FakeConnection:
    def __init__(self) -> None:
        self.log: list = []

    def cursor(self):
        return FakeCursor(self.log)


def test_literals_for_databricks() -> None:
    assert sql_literal(None) == "NULL"
    assert sql_literal(Decimal("10.50")) == "10.50"
    assert sql_literal("it's") == "'it\\'s'"  # Databricks escapes a quote with a backslash
    assert sql_literal(date(2026, 6, 30)) == "DATE '2026-06-30'"


def test_portfolio_becomes_a_temporary_view() -> None:
    con = FakeConnection()
    session = DatabricksSession(con, "fundlens")
    session.temp_table(
        "pp", [("ticker", "varchar"), ("amount_usd", "decimal(18, 2)")], [("VOO", Decimal("1.50"))]
    )
    session.temp_table("empty", [("ticker", "varchar")], [])
    (full, _), (empty, _) = con.log
    assert full.startswith("create or replace temporary view pp as select cast(ticker as STRING)")
    assert "values ('VOO', 1.50) as v(ticker, amount_usd)" in full
    assert empty.endswith("where false")


def test_queries_are_translated_and_keep_named_parameters() -> None:
    con = FakeConnection()
    DatabricksSession(con, "fundlens").query(
        "select * from gold.issuer where q = $quarter", {"quarter": "2026q3"}
    )
    ((sql, params),) = con.log
    assert "fundlens.gold.issuer" in sql and ":quarter" in sql and params == {"quarter": "2026q3"}


def test_bronze_reads_every_column_as_string_without_quoting() -> None:
    sql = read_files_sql("/Volumes/fundlens/bronze/landing/2026q3/SUBMISSION.tsv", ["A", "B"])
    assert "sep => '\\t'" in sql and "quote => ''" in sql and "FAILFAST" in sql
    assert "schema => '`A` STRING, `B` STRING'" in sql


@pytest.mark.parametrize("command", ["lineage", "profile"])
def test_local_only_commands_refuse_prod(command: str) -> None:
    assert main([command, "--env", "prod"]) == 2
