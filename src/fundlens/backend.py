"""Where the SQL runs: DuckDB on this machine (dev) or a Databricks SQL warehouse (prod).

The SQL files are written once, in DuckDB's dialect. A backend prepares each statement for its
engine before it runs:
- DuckDB runs it as it is.
- Databricks gets it translated by sqlglot (``strptime`` becomes ``to_timestamp``, ``$quarter``
  becomes ``:quarter``, DuckDB's NULL ordering is spelled out), with the catalog put in front of
  every layer table (``silver.holding`` becomes ``fundlens.silver.holding``).

Connecting to Databricks comes with step 4 of CLOUD_PLAN.md; until then only the translation is
here, and it is tested on every SQL file so step 4 starts from SQL known to translate.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import sqlglot
from sqlglot import exp

from fundlens.config import Config

LAYER_SCHEMAS = ("bronze", "ref", "silver", "gold")


class BackendNotReady(RuntimeError):
    """The chosen environment's backend cannot run yet."""


@dataclass(frozen=True)
class DuckDBBackend:
    database_path: Path
    name: str = "duckdb"

    def prepare(self, sql: str) -> str:
        return sql


@dataclass(frozen=True)
class DatabricksBackend:
    catalog: str
    name: str = "databricks"

    def prepare(self, sql: str) -> str:
        """The statement in Databricks SQL, with the catalog on every layer table."""
        tree = sqlglot.parse_one(sql, read="duckdb")
        for table in tree.find_all(exp.Table):
            if table.db in LAYER_SCHEMAS and not table.catalog:
                table.set("catalog", exp.to_identifier(self.catalog))
        return tree.sql(dialect="databricks", pretty=True)

    def connect(self) -> None:
        raise BackendNotReady(
            "the Databricks backend is wired up in step 4 of CLOUD_PLAN.md; "
            "until then use --env dev"
        )


Backend = DuckDBBackend | DatabricksBackend


def backend_for(config: Config) -> Backend:
    if config.backend == "databricks":
        assert config.databricks is not None  # Config checks this when it is built
        return DatabricksBackend(config.databricks.catalog)
    return DuckDBBackend(config.database_path)
