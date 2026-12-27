"""Load a quarter into Databricks (prod) and build silver and gold there.

The same steps as ``ingest.py`` and ``transform.py`` for DuckDB, with the same rules:
- bronze keeps every TSV column as STRING, exactly as delivered, plus dataset_quarter, source_file
  and loaded_at; a quarter is deleted and loaded again, so a re-run replaces it (idempotent);
- the loaded row count must equal the file's data lines, or the load stops;
- silver and gold run the same SQL files as DuckDB, translated by sqlglot (``backend.py``).

The raw files are read from the landing volume, ``<landing_volume>/<quarter>/<TABLE>.tsv``.
``read_files`` and the volume paths are Databricks-only, as ``read_csv`` is DuckDB-only in dev.

Difference from DuckDB: a SQL warehouse runs each statement on its own, so a failed model build
leaves the models before it rebuilt. Running ``fundlens model --env prod`` again repairs that.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime

from fundlens.backend import DatabricksBackend, DatabricksSession, translate
from fundlens.config import Config
from fundlens.ingest import (
    LINEAGE_COLUMNS,
    RAW_TABLES,
    TICKER_MAP_COLUMNS,
    TICKER_MAP_FIELDS,
    IngestError,
    IngestResult,
    TableLoad,
)
from fundlens.transform import (
    MODEL_SQL_DIR,
    Model,
    ModelBuild,
    TransformError,
    TransformResult,
    load_models,
)

log = logging.getLogger(__name__)

TICKER_FILE = "company_tickers_mf.json"


def _quote(identifier: str) -> str:
    return "`" + identifier.replace("`", "``") + "`"


def _string(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _first_line(path: str, profile: str | None, host: str | None) -> str:
    """The header line of a file in a volume, read without downloading the whole file."""
    from databricks.sdk import WorkspaceClient

    client = WorkspaceClient(host=host, profile=profile)
    try:
        stream = client.files.download(path).contents
    except Exception as error:  # the SDK raises NotFound and friends
        raise IngestError(f"cannot read {path}: {error}") from error
    with stream:
        head = b""
        while b"\n" not in head:
            chunk = stream.read(64 * 1024)
            if not chunk:
                break
            head += chunk
    return head.split(b"\n", 1)[0].decode("utf-8").rstrip("\r")


def read_files_sql(path: str, header: list[str]) -> str:
    """read_files over one TSV with every column a STRING, named from the file's own header.

    quote '' turns quoting off, as in DuckDB: the files have none, and values contain apostrophes
    and double quotes.
    """
    schema = ", ".join(f"{_quote(c)} STRING" for c in header)
    return (
        f"read_files({_string(path)}, format => 'csv', sep => '\\t', header => true, "
        f"quote => '', escape => '', multiLine => false, mode => 'FAILFAST', "
        f"schema => {_string(schema)})"
    )


def load_table(
    session: DatabricksSession,
    folder: str,
    table: str,
    quarter: str,
    loaded_at: datetime,
    header: list[str],
) -> TableLoad:
    started = time.perf_counter()
    path = f"{folder}/{table}.tsv"
    target = f"{session.catalog}.bronze.{_quote(table)}"
    existing = [
        r[0]
        for r in session.native(
            f"select column_name from {session.catalog}.information_schema.columns "
            "where table_catalog = :c "
            "and table_schema = 'bronze' and table_name = :t order by ordinal_position",
            {"c": session.catalog, "t": table.lower()},
        )
    ]
    expected = header + list(LINEAGE_COLUMNS)
    if not existing:
        columns = ", ".join(f"{_quote(c)} STRING" for c in header)
        session.native(
            f"create table {target} ({columns}, dataset_quarter STRING NOT NULL, "
            "source_file STRING NOT NULL, loaded_at TIMESTAMP NOT NULL)"
        )
    elif [c.lower() for c in existing] != [c.lower() for c in expected]:
        raise IngestError(
            f"{table}: header differs from bronze.{table}; schema drift needs a decision"
        )
    params = {"quarter": quarter, "file": f"{table}.tsv", "loaded_at": loaded_at}
    session.native(f"delete from {target} where dataset_quarter = :quarter", params)
    columns = ", ".join(_quote(c) for c in expected)
    session.native(
        f"insert into {target} ({columns}) select *, :quarter, :file, :loaded_at "
        f"from {read_files_sql(path, header)}",
        params,
    )
    rows = session.native(f"select count(*) from {target} where dataset_quarter = :quarter", params)
    lines = session.native(
        f"select count(*) - 1 from read_files({_string(path)}, format => 'text')"
    )
    rows_n, lines_n = rows[0][0], lines[0][0]
    if rows_n != lines_n:
        session.native(f"delete from {target} where dataset_quarter = :quarter", params)
        raise IngestError(
            f"{table}: loaded {rows_n:,} rows but the file has {lines_n:,} data lines"
        )
    seconds = time.perf_counter() - started
    log.info("bronze.%s  %s rows  %.1f s", table, f"{rows_n:,}", seconds)
    return TableLoad(table, rows_n, lines_n, seconds)


def load_ticker_map(
    session: DatabricksSession, path: str, quarter: str, loaded_at: datetime
) -> int:
    """Replace the quarter's snapshot in ref.fund_tickers from the landing volume's ticker map."""
    source = (
        f"read_files({_string(path)}, format => 'json', multiLine => true, "
        "schema => 'fields array<string>, data array<array<string>>')"
    )
    fields = session.native(f"select to_json(fields) from {source}")[0][0]
    fields = json.loads(fields)  # arrays arrive as JSON text without pyarrow, so ask for JSON
    if list(fields)[: len(TICKER_MAP_FIELDS)] != list(TICKER_MAP_FIELDS):
        raise IngestError(f"{TICKER_FILE}: expected fields {list(TICKER_MAP_FIELDS)}, got {fields}")
    target = f"{session.catalog}.ref.fund_tickers"
    existing = [
        r[0].lower()
        for r in session.native(
            f"select column_name from {session.catalog}.information_schema.columns "
            "where table_catalog = :c and table_schema = 'ref' and table_name = 'fund_tickers' "
            "order by ordinal_position",
            {"c": session.catalog},
        )
    ]
    if existing and existing != list(TICKER_MAP_COLUMNS):
        log.warning("ref.fund_tickers: old layout without snapshots, table recreated")
        session.native(f"drop table {target}")
        existing = []
    if not existing:
        session.native(
            f"create table {target} (ticker STRING, class_id STRING, series_id STRING, "
            "cik STRING, dataset_quarter STRING NOT NULL, source_file STRING NOT NULL, "
            "loaded_at TIMESTAMP NOT NULL)"
        )
    params = {"quarter": quarter, "file": TICKER_FILE, "loaded_at": loaded_at}
    session.native(f"delete from {target} where dataset_quarter = :quarter", params)
    session.native(
        f"insert into {target} "
        "select nullif(upper(trim(d[3])), ''), d[2], d[1], lpad(d[0], 10, '0'), "
        f":quarter, :file, :loaded_at from (select explode(data) as d from {source})",
        params,
    )
    rows = session.native(
        f"select count(*) from {target} where dataset_quarter = :quarter", params
    )[0][0]
    log.info("ref.fund_tickers  %s rows", f"{rows:,}")
    return rows


def ingest_quarter(config: Config, backend: DatabricksBackend) -> IngestResult:
    assert config.databricks is not None
    started = time.perf_counter()
    loaded_at = datetime.now(UTC).replace(tzinfo=None)
    folder = f"{config.databricks.landing_volume.rstrip('/')}/{config.quarter}"
    headers = {
        t: _first_line(f"{folder}/{t}.tsv", backend.profile, backend.host).split("\t")
        for t in RAW_TABLES
    }
    with backend.session() as session:
        loads = [
            load_table(session, folder, t, config.quarter, loaded_at, headers[t])
            for t in RAW_TABLES
        ]
        ticker_rows = load_ticker_map(session, f"{folder}/{TICKER_FILE}", config.quarter, loaded_at)
    return IngestResult(loads, ticker_rows, time.perf_counter() - started)


def _describe(session: DatabricksSession, what: str) -> list[tuple[str, str]]:
    rows = session.native(f"describe {what}")
    columns = []
    for name, data_type, *_ in rows:
        if not name or name.startswith("#"):  # partition and detail sections come after a blank
            break
        columns.append((name.lower(), data_type.lower()))
    return columns


def build_model(session: DatabricksSession, model: Model, quarter: str) -> ModelBuild:
    """Replace the quarter's rows of the model's table, as transform.build_model does in DuckDB."""
    started = time.perf_counter()
    target = f"{session.catalog}.{model.table}"
    # The quarter goes in as a literal: DESCRIBE QUERY and CREATE TABLE AS take no parameters.
    # It is safe to inline because Config only accepts the pattern 2026q3.
    query = translate(f"select * from (\n{model.sql}\n) as model", session.catalog).replace(
        ":quarter", f"'{quarter}'"
    )
    wanted = _describe(session, f"query {query}")
    if "dataset_quarter" not in [n for n, _ in wanted]:
        raise TransformError(f"{model.table}: the model must return dataset_quarter")
    exists = session.native(
        f"select count(*) from {session.catalog}.information_schema.tables "
        "where table_catalog = :c "
        "and table_schema = :s and table_name = :t",
        {"c": session.catalog, "s": model.layer, "t": model.name},
    )[0][0]
    if exists and _describe(session, f"table {target}") != wanted:
        log.warning("%s: columns changed, table recreated; rebuild other quarters", model.table)
        session.native(f"drop table {target}")
        exists = 0
    if not exists:
        session.native(f"create table {target} as {query} limit 0")
    session.native(f"delete from {target} where dataset_quarter = '{quarter}'")
    session.native(f"insert into {target} {query}")
    rows = session.native(f"select count(*) from {target} where dataset_quarter = '{quarter}'")
    seconds = time.perf_counter() - started
    log.info("%s  %s rows  %.1f s", model.table, f"{rows[0][0]:,}", seconds)
    return ModelBuild(model.table, rows[0][0], seconds)


def build_quarter(
    config: Config, backend: DatabricksBackend, sql_dir=MODEL_SQL_DIR
) -> TransformResult:
    started = time.perf_counter()
    models = load_models(sql_dir)
    with backend.session() as session:
        loaded = session.native(
            f"select count(*) from {session.catalog}.bronze.SUBMISSION "
            "where dataset_quarter = :quarter",
            {"quarter": config.quarter},
        )[0][0]
        if not loaded:
            raise TransformError(f"bronze has no rows for {config.quarter}: run ingest first")
        builds = [build_model(session, m, config.quarter) for m in models]
    return TransformResult(builds, time.perf_counter() - started)
