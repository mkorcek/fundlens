"""The backend switch: DuckDB runs the SQL as written; Databricks gets it translated by sqlglot."""

import re
from pathlib import Path

import pytest
import sqlglot

from fundlens.backend import BackendNotReady, DatabricksBackend, DuckDBBackend, backend_for
from fundlens.cli import parse_config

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
