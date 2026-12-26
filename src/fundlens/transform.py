"""Build the silver and gold layers for one quarter from the bronze layer.

Each model is one SELECT in sql/<layer>/NN_<name>.sql and becomes the table <layer>.<name>. The
files run in layer order (silver, then gold) and file order, so a model may read any model before
it. Every model filters on $quarter and returns a dataset_quarter column, so a rebuild deletes and
re-inserts that quarter only and leaves other quarters alone (idempotent, like ingest).

The SQL files hold only SELECTs; the table handling (create, delete, insert) lives here. That
keeps the models free of DuckDB DDL, so they can move to another engine with few changes.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

import duckdb

from fundlens.config import PROJECT_ROOT, Config
from fundlens.ingest import connect

log = logging.getLogger(__name__)

MODEL_SQL_DIR = PROJECT_ROOT / "sql"
LAYERS: tuple[str, ...] = ("silver", "gold")


class TransformError(RuntimeError):
    """The models cannot be built; the quarter's silver and gold tables are left unchanged."""


@dataclass(frozen=True)
class Model:
    layer: str
    name: str
    sql: str

    @property
    def table(self) -> str:
        return f"{self.layer}.{self.name}"


@dataclass(frozen=True)
class ModelBuild:
    table: str
    rows: int
    seconds: float


@dataclass(frozen=True)
class TransformResult:
    models: list[ModelBuild]
    seconds: float


def load_models(sql_dir: Path = MODEL_SQL_DIR) -> list[Model]:
    models = []
    for layer in LAYERS:
        for path in sorted((sql_dir / layer).glob("*.sql")):
            prefix, _, name = path.stem.partition("_")
            if not (prefix.isdigit() and name):
                raise ValueError(f"{path}: model files are named NN_<name>.sql")
            sql = path.read_text(encoding="utf-8").strip()
            if sql.endswith(";"):
                raise ValueError(f"{path}: end the SELECT without a semicolon")
            models.append(Model(layer, name, sql))
    return models


def _columns(con: duckdb.DuckDBPyConnection, sql: str, params: dict) -> list[tuple[str, str]]:
    """(name, type) of a query's result, without running it."""
    return [(r[0], r[1]) for r in con.execute(f"describe {sql}", params).fetchall()]


def _table_columns(con: duckdb.DuckDBPyConnection, table: str) -> list[tuple[str, str]]:
    schema, name = table.split(".")
    return [
        (r[0], r[1])
        for r in con.execute(
            "select column_name, data_type from information_schema.columns "
            "where table_schema = ? and table_name = ? order by ordinal_position",
            [schema, name],
        ).fetchall()
    ]


def build_model(con: duckdb.DuckDBPyConnection, model: Model, quarter: str) -> ModelBuild:
    """Replace the quarter's rows of model.table with the model's result.

    Runs inside the caller's transaction. If the model's columns changed since the table was
    created, the table is dropped and recreated: it is derived data, but other quarters in it
    then need a rebuild, which is logged.
    """
    started = time.perf_counter()
    params = {"quarter": quarter}
    query = f"select * from (\n{model.sql}\n) as model"
    wanted = _columns(con, query, params)
    if "dataset_quarter" not in [name for name, _ in wanted]:
        raise TransformError(f"{model.table}: the model must return dataset_quarter")
    existing = _table_columns(con, model.table)
    if existing and existing != wanted:
        log.warning("%s: columns changed, table recreated; rebuild other quarters", model.table)
        con.execute(f"drop table {model.table}")
        existing = []
    if not existing:
        con.execute(f"create table {model.table} as {query} limit 0", params)
    con.execute(f"delete from {model.table} where dataset_quarter = $quarter", params)
    con.execute(f"insert into {model.table} {query}", params)
    rows = con.execute(
        f"select count(*) from {model.table} where dataset_quarter = $quarter", params
    ).fetchone()[0]
    seconds = time.perf_counter() - started
    log.info("%s  %s rows  %.1f s", model.table, f"{rows:,}", seconds)
    return ModelBuild(model.table, rows, seconds)


def build_quarter(config: Config, sql_dir: Path = MODEL_SQL_DIR) -> TransformResult:
    """Build every model for config.quarter in one transaction: all of them or none."""
    started = time.perf_counter()
    if not config.database_path.exists():
        raise TransformError(f"no database at {config.database_path}: run ingest first")
    models = load_models(sql_dir)
    con = connect(config.database_path)
    try:
        loaded = con.execute(
            "select count(*) from information_schema.tables "
            "where table_schema = 'bronze' and table_name = 'SUBMISSION'"
        ).fetchone()[0]
        if (
            not loaded
            or not con.execute(
                "select count(*) from bronze.SUBMISSION where dataset_quarter = ?", [config.quarter]
            ).fetchone()[0]
        ):
            raise TransformError(f"bronze has no rows for {config.quarter}: run ingest first")
        con.execute("begin transaction")
        try:
            for layer in LAYERS:
                con.execute(f"create schema if not exists {layer}")
            builds = [build_model(con, m, config.quarter) for m in models]
            con.execute("commit")
        except Exception:
            con.execute("rollback")
            raise
    finally:
        con.close()
    return TransformResult(builds, time.perf_counter() - started)
