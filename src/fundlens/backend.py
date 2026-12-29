"""Where the SQL runs: DuckDB on this machine (dev) or a Databricks SQL warehouse (prod).

The SQL files are written once, in DuckDB's dialect. A backend prepares each statement for its
engine before it runs:
- DuckDB runs it as it is.
- Databricks gets it translated by sqlglot (``strptime`` becomes ``to_timestamp``, ``$quarter``
  becomes ``:quarter``, DuckDB's NULL ordering is spelled out), with the catalog put in front of
  every layer table (``silver.holding`` becomes ``fundlens.silver.holding``).

A *session* is an open connection with the few operations the pipeline needs: run a query with
named parameters, and hand a small set of rows (the portfolio) to the SQL as a temporary table.
``with backend.session() as s:`` opens one and closes it at the end, like ``using`` in C#.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

import sqlglot
from sqlglot import exp

from fundlens.config import Config

LAYER_SCHEMAS = ("bronze", "ref", "silver", "gold")


class BackendNotReady(RuntimeError):
    """The chosen environment's backend cannot run: settings or sign-in are missing."""


class Session(Protocol):
    """What the pipeline needs from an open connection. A Protocol is like a C# interface that a
    class satisfies by having the methods, without declaring that it implements it."""

    backend: str

    def query(self, sql: str, params: Mapping[str, Any] | None = None) -> list[tuple]: ...

    def execute(self, sql: str, params: Mapping[str, Any] | None = None) -> None: ...

    def arrow_batches(self, sql: str, params: Mapping[str, Any] | None = None) -> Iterator[Any]: ...

    def temp_table(
        self, name: str, columns: Sequence[tuple[str, str]], rows: Sequence[Sequence[Any]]
    ) -> None: ...


# --- DuckDB ---------------------------------------------------------------------------------


BATCH_ROWS = 250_000


class DuckDBSession:
    backend = "duckdb"

    def __init__(self, con: Any) -> None:
        self.con = con

    def query(self, sql: str, params: Mapping[str, Any] | None = None) -> list[tuple]:
        return self.con.execute(sql, dict(params or {})).fetchall()

    def execute(self, sql: str, params: Mapping[str, Any] | None = None) -> None:
        self.con.execute(sql, dict(params or {}))

    def arrow_batches(self, sql: str, params: Mapping[str, Any] | None = None) -> Iterator[Any]:
        """A large result in pieces, as Arrow tables (needs pyarrow), not all in memory at once."""
        yield from self.con.execute(sql, dict(params or {})).to_arrow_reader(BATCH_ROWS)

    def temp_table(
        self, name: str, columns: Sequence[tuple[str, str]], rows: Sequence[Sequence[Any]]
    ) -> None:
        definition = ", ".join(f"{c} {t}" for c, t in columns)
        self.con.execute(f"create or replace temp table {name} ({definition})")
        if rows:
            marks = ", ".join("?" for _ in columns)
            self.con.executemany(f"insert into {name} values ({marks})", [list(r) for r in rows])


@dataclass(frozen=True)
class DuckDBBackend:
    database_path: Path
    name: str = "duckdb"

    def prepare(self, sql: str) -> str:
        return sql

    @contextmanager
    def session(self, read_only: bool = True) -> Iterator[DuckDBSession]:
        import duckdb

        con = duckdb.connect(str(self.database_path), read_only=read_only)
        try:
            yield DuckDBSession(con)
        finally:
            con.close()


# --- Databricks -----------------------------------------------------------------------------


def sql_literal(value: Any) -> str:
    """A Python value as a Databricks SQL literal (for the few rows handed over as VALUES)."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int | Decimal):
        return str(value)
    if isinstance(value, datetime):
        return f"TIMESTAMP '{value.isoformat(sep=' ')}'"
    if isinstance(value, date):
        return f"DATE '{value.isoformat()}'"
    # exp.Literal escapes quotes and backslashes the way Databricks reads them.
    return exp.Literal.string(str(value)).sql(dialect="databricks")


def translate(sql: str, catalog: str) -> str:
    """DuckDB SQL as Databricks SQL, with the catalog on every layer table."""
    tree = sqlglot.parse_one(sql, read="duckdb")
    for table in tree.find_all(exp.Table):
        if table.db in LAYER_SCHEMAS and not table.catalog:
            table.set("catalog", exp.to_identifier(catalog))
    return tree.sql(dialect="databricks", pretty=True)


class DatabricksSession:
    backend = "databricks"

    def __init__(self, con: Any, catalog: str) -> None:
        self.con = con
        self.catalog = catalog

    def native(self, sql: str, params: Mapping[str, Any] | None = None) -> list[tuple]:
        """Run Databricks SQL as written, with :name parameters; rows if the statement has any."""
        with self.con.cursor() as cursor:
            cursor.execute(sql, dict(params or {}) or None)
            return [tuple(r) for r in cursor.fetchall()] if cursor.description else []

    def query(self, sql: str, params: Mapping[str, Any] | None = None) -> list[tuple]:
        return self.native(translate(sql, self.catalog), params)

    def execute(self, sql: str, params: Mapping[str, Any] | None = None) -> None:
        self.native(translate(sql, self.catalog), params)

    def arrow_batches(self, sql: str, params: Mapping[str, Any] | None = None) -> Iterator[Any]:
        with self.con.cursor() as cursor:
            cursor.execute(translate(sql, self.catalog), dict(params or {}) or None)
            while (batch := cursor.fetchmany_arrow(BATCH_ROWS)).num_rows:
                yield batch

    def temp_table(
        self, name: str, columns: Sequence[tuple[str, str]], rows: Sequence[Sequence[Any]]
    ) -> None:
        # SQL warehouses have no temporary tables; a temporary view over VALUES lives as long as
        # the session, which is all the engine needs.
        typed = ", ".join(
            f"cast({c} as {exp.DataType.build(t, dialect='duckdb').sql('databricks')}) as {c}"
            for c, t in columns
        )
        names = ", ".join(c for c, _ in columns)
        if rows:
            values = ", ".join("(" + ", ".join(sql_literal(v) for v in r) + ")" for r in rows)
            source = f"values {values} as v({names})"
        else:
            nulls = ", ".join(f"null as {c}" for c, _ in columns)
            source = f"(select {nulls}) as v where false"
        self.native(f"create or replace temporary view {name} as select {typed} from {source}")


@dataclass(frozen=True)
class DatabricksBackend:
    catalog: str
    host: str | None = None
    warehouse_id: str | None = None
    profile: str | None = None
    name: str = "databricks"

    def prepare(self, sql: str) -> str:
        return translate(sql, self.catalog)

    def connect(self) -> Any:
        """A databricks-sql-connector connection; sign-in comes from the Databricks CLI profile."""
        if not self.host or not self.warehouse_id:
            raise BackendNotReady(
                "prod needs host and warehouse_id: set them in fundlens.local.yaml, or "
                "DATABRICKS_HOST and FUNDLENS_WAREHOUSE_ID"
            )
        from databricks import sql as dbsql
        from databricks.sdk.core import Config as SdkConfig

        sdk = SdkConfig(host=self.host, profile=self.profile)
        return dbsql.connect(
            server_hostname=sdk.hostname,
            http_path=f"/sql/1.0/warehouses/{self.warehouse_id}",
            credentials_provider=lambda: sdk.authenticate,
        )

    @contextmanager
    def session(self, read_only: bool = True) -> Iterator[DatabricksSession]:
        con = self.connect()
        try:
            yield DatabricksSession(con, self.catalog)
        finally:
            con.close()


Backend = DuckDBBackend | DatabricksBackend


def backend_for(config: Config) -> Backend:
    if config.backend == "databricks":
        d = config.databricks
        assert d is not None  # Config checks this when it is built
        return DatabricksBackend(d.catalog, d.host, d.warehouse_id, d.profile)
    return DuckDBBackend(config.database_path)
