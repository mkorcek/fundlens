"""Load one N-PORT quarter into the bronze layer of the DuckDB database.

bronze.<TABLE> holds the TSV columns as VARCHAR exactly as delivered, plus three lineage columns:
dataset_quarter, source_file and loaded_at. Loading a quarter first deletes that quarter's rows,
so a re-run replaces it and leaves other quarters alone (idempotent).

ref.fund_tickers holds the SEC ticker map (ticker -> class -> series -> CIK) as it was when each
quarter was loaded: one snapshot per dataset_quarter, replaced only when that quarter is loaded
again. The SEC publishes only its current list, so this keeps old quarters resolvable after a
ticker moves or disappears.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from fundlens.config import Config

log = logging.getLogger(__name__)

RAW_TABLES: tuple[str, ...] = (
    "SUBMISSION",
    "REGISTRANT",
    "FUND_REPORTED_INFO",
    "FUND_REPORTED_HOLDING",
    "IDENTIFIERS",
)
LINEAGE_COLUMNS: tuple[str, ...] = ("dataset_quarter", "source_file", "loaded_at")
TICKER_MAP_FIELDS: tuple[str, ...] = ("cik", "seriesId", "classId", "symbol")
TICKER_MAP_COLUMNS: tuple[str, ...] = (
    "ticker",
    "class_id",
    "series_id",
    "cik",
    "dataset_quarter",
    "source_file",
    "loaded_at",
)


class IngestError(RuntimeError):
    """The delivery does not match what the loader expects; nothing for that table is kept."""


@dataclass(frozen=True)
class TableLoad:
    table: str
    rows: int
    file_lines: int
    seconds: float


def connect(database_path: Path) -> duckdb.DuckDBPyConnection:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(database_path))
    # Lets DuckDB stream large files without keeping their order in memory; row order in bronze
    # carries no meaning. DuckDB-specific setting (DECISIONS.md #5).
    con.execute("SET preserve_insertion_order = false")
    return con


def count_data_lines(path: Path) -> int:
    """Lines in the file minus the header, counted on the raw bytes."""
    lines = 0
    last = b"\n"
    with path.open("rb") as handle:
        while chunk := handle.read(16 * 1024 * 1024):  # := reads and tests in one step
            lines += chunk.count(b"\n")
            last = chunk[-1:]
    if last != b"\n":  # a final line without a newline still counts
        lines += 1
    return max(lines - 1, 0)


def read_header(path: Path) -> list[str]:
    with path.open("r", encoding="utf-8") as handle:
        return handle.readline().rstrip("\r\n").split("\t")


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _existing_columns(con: duckdb.DuckDBPyConnection, schema: str, table: str) -> list[str] | None:
    rows = con.execute(
        "select column_name from information_schema.columns "
        "where table_schema = ? and table_name = ? order by ordinal_position",
        [schema, table],
    ).fetchall()
    return [r[0] for r in rows] or None


def _sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _read_csv_sql(path: Path, header: list[str]) -> str:
    # Every column as VARCHAR from the file's own header, with no type sniffing; casting happens
    # in silver. quote='' and escape='' because the files have no quoting and values contain
    # apostrophes. read_csv is DuckDB-specific (bronze layer only).
    columns = ", ".join(f"{_sql_string(c)}: 'VARCHAR'" for c in header)
    return (
        f"read_csv({_sql_string(str(path))}, delim='\\t', header=true, quote='', escape='', "
        f"auto_detect=false, columns={{{columns}}})"
    )


def bronze_insert_sql(table: str, path: Path, header: list[str]) -> str:
    """The statement that loads one TSV into bronze; parameters: quarter, file name, loaded_at."""
    column_list = ", ".join(_quote(c) for c in [*header, *LINEAGE_COLUMNS])
    select_list = ", ".join(_quote(c) for c in header)
    return (
        f"insert into bronze.{_quote(table)} ({column_list}) "
        f"select {select_list}, ?, ?, ? from {_read_csv_sql(path, header)}"
    )


def load_table(
    con: duckdb.DuckDBPyConnection, raw_dir: Path, table: str, quarter: str, loaded_at: datetime
) -> TableLoad:
    path = raw_dir / f"{table}.tsv"
    if not path.exists():
        raise IngestError(f"{table}: file not found: {path}")
    started = time.perf_counter()
    header = read_header(path)
    target = f"bronze.{_quote(table)}"
    existing = _existing_columns(con, "bronze", table)
    expected = header + list(LINEAGE_COLUMNS)
    if existing is None:
        column_defs = ", ".join(f"{_quote(c)} VARCHAR" for c in header)
        con.execute(
            f"create table {target} ({column_defs}, dataset_quarter VARCHAR NOT NULL, "
            "source_file VARCHAR NOT NULL, loaded_at TIMESTAMP NOT NULL)"
        )
    elif existing != expected:
        added = [c for c in expected if c not in existing]
        missing = [c for c in existing if c not in expected]
        raise IngestError(
            f"{table}: header differs from bronze.{table} (new: {added}, missing: {missing}); "
            "schema drift needs a decision before loading"
        )

    con.execute("begin transaction")
    try:
        con.execute(f"delete from {target} where dataset_quarter = ?", [quarter])
        con.execute(bronze_insert_sql(table, path, header), [quarter, path.name, loaded_at])
        rows = con.execute(
            f"select count(*) from {target} where dataset_quarter = ?", [quarter]
        ).fetchone()[0]
        file_lines = count_data_lines(path)
        if rows != file_lines:
            raise IngestError(
                f"{table}: loaded {rows:,} rows but the file has {file_lines:,} data lines"
            )
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    seconds = time.perf_counter() - started
    log.info("bronze.%s  %s rows  %.1f s", table, f"{rows:,}", seconds)
    return TableLoad(table, rows, file_lines, seconds)


def ticker_map_insert_sql(path: Path) -> str:
    """The statement that fills ref.fund_tickers; parameters: quarter, file name, loaded_at."""
    return (
        "insert into ref.fund_tickers "
        "select nullif(upper(trim(d[4] ->> '$')), ''), d[3] ->> '$', d[2] ->> '$', "
        "lpad(d[1] ->> '$', 10, '0'), ?, ?, ? "
        f"from (select unnest(data) as d from read_json({_sql_string(str(path))}, "
        "columns={'fields': 'VARCHAR[]', 'data': 'JSON[][]'}))"
    )


def load_ticker_map(
    con: duckdb.DuckDBPyConnection, path: Path, quarter: str, loaded_at: datetime
) -> int:
    """Replace the quarter's snapshot in ref.fund_tickers from company_tickers_mf.json.

    Returns the snapshot's row count. A table from before snapshots (no dataset_quarter) is
    recreated; it held only one, undated, copy of the list.

    The file is {"fields": [...], "data": [[cik, seriesId, classId, symbol], ...]}. Parsing is
    set-based in DuckDB (row-by-row inserts took over a minute for 28k rows). read_json and the
    ->> JSON operator are DuckDB-specific (ref layer only).
    """
    fields = json.loads(path.read_text(encoding="utf-8")).get("fields")
    if fields is None or list(fields)[: len(TICKER_MAP_FIELDS)] != list(TICKER_MAP_FIELDS):
        raise IngestError(f"{path.name}: expected fields {list(TICKER_MAP_FIELDS)}, got {fields}")
    con.execute("begin transaction")
    try:
        existing = _existing_columns(con, "ref", "fund_tickers")
        if existing is not None and existing != list(TICKER_MAP_COLUMNS):
            log.warning("ref.fund_tickers: old layout without snapshots, table recreated")
            con.execute("drop table ref.fund_tickers")
            existing = None
        if existing is None:
            con.execute(
                "create table ref.fund_tickers (ticker VARCHAR, class_id VARCHAR, "
                "series_id VARCHAR, cik VARCHAR, dataset_quarter VARCHAR NOT NULL, "
                "source_file VARCHAR NOT NULL, loaded_at TIMESTAMP NOT NULL)"
            )
        con.execute("delete from ref.fund_tickers where dataset_quarter = ?", [quarter])
        con.execute(ticker_map_insert_sql(path), [quarter, path.name, loaded_at])
        rows = con.execute(
            "select count(*) from ref.fund_tickers where dataset_quarter = ?", [quarter]
        ).fetchone()[0]
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    log.info("ref.fund_tickers  %s rows", f"{rows:,}")
    return rows


@dataclass(frozen=True)
class IngestResult:
    tables: list[TableLoad]
    ticker_rows: int | None  # None when the ticker map file is missing
    seconds: float


def ingest_quarter(config: Config) -> IngestResult:
    started = time.perf_counter()
    loaded_at = datetime.now(UTC).replace(tzinfo=None)  # stored as UTC
    con = connect(config.database_path)
    try:
        con.execute("create schema if not exists bronze")
        con.execute("create schema if not exists ref")
        loads = [load_table(con, config.raw_dir, t, config.quarter, loaded_at) for t in RAW_TABLES]
        ticker_rows = None
        if config.ticker_map_path.exists():
            ticker_rows = load_ticker_map(con, config.ticker_map_path, config.quarter, loaded_at)
        else:
            log.warning(
                "ticker map not found: %s (ref.fund_tickers not loaded)", config.ticker_map_path
            )
    finally:
        con.close()
    return IngestResult(loads, ticker_rows, time.perf_counter() - started)
