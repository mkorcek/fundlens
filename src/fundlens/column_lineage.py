"""Column-level lineage: where every silver and gold column comes from.

The tracing is done by sqlglot, a SQL parser, on the same model files that build the tables. For
each output column it follows the SELECT, any CTEs and the joins back to the columns of the tables
the model reads, and the result is tagged:

- passed through: the same value under the same name,
- renamed: the same value under another name,
- cast: the same value converted to another type (text to date, decimal, ...),
- computed: anything else (CASE, functions, aggregates, window functions), with its formula,
- constant: set without reading a column, such as the quarter being built,
- loaded: a bronze column, read as text from the delivered file.

A column is also marked "joined in" when its value comes from a table joined to the model's main
(FROM) table rather than from that table itself; the join is shown.

Bronze and ref tables are where the trace ends: their columns come from the delivered files, so the
file and its field are named instead of a SQL model. The schema of every table is derived without
the database (file headers, then each model's own output columns, in build order), so the page can
be built and tested from the SQL alone; the database only adds data types and row counts.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

import sqlglot
from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlglot import exp
from sqlglot.lineage import Node as SqlNode
from sqlglot.lineage import lineage
from sqlglot.optimizer.qualify import qualify

from fundlens.backend import Session
from fundlens.config import Config
from fundlens.ingest import LINEAGE_COLUMNS, RAW_TABLES, TICKER_MAP_COLUMNS, read_header
from fundlens.lineage import TEMPLATES_DIR, Node, attach_stats, build_graph
from fundlens.transform import MODEL_SQL_DIR, load_models

DIALECT = "duckdb"
REF_TICKER_COLUMNS = TICKER_MAP_COLUMNS
# ref.fund_tickers is filled by position from the JSON rows [cik, seriesId, classId, symbol]
# (ingest.ticker_map_insert_sql), so its column lineage is written out here instead of parsed.
REF_TICKER_LINEAGE = {
    "ticker": ("computed", "symbol", "nullif(upper(trim(symbol)), '')"),
    "class_id": ("renamed", "classId", "classId"),
    "series_id": ("renamed", "seriesId", "seriesId"),
    "cik": ("computed", "cik", "lpad(cik, 10, '0')"),
}
LOAD_CONSTANTS = {
    "dataset_quarter": "the quarter given to fundlens ingest",
    "source_file": "the name of the delivered file",
    "loaded_at": "the time of the load",
}
AGGREGATES = (exp.AggFunc, exp.Window)


@dataclass
class Step:
    """One hop inside a model: a CTE (or the final SELECT) and the expression it uses."""

    at: str
    sql: str


@dataclass
class Column:
    name: str
    kind: str  # passed through, renamed, cast, computed, constant or loaded
    formula: str = ""
    sources: list[list[str]] = field(default_factory=list)  # [table, column]; column "*" = rows
    steps: list[Step] = field(default_factory=list)
    joined: str = ""  # the join clause, when the value comes from a joined table
    note: str = ""  # where the trace ends: the delivered file and its field
    type: str = ""
    engine: list[str] = field(default_factory=list)  # engine SQL files that read this column


@dataclass
class Table:
    id: str
    layer: str
    description: str
    sql: str
    upstream: list[str]
    detail: str = ""
    rows: int | None = None
    depth: int = 0
    columns: list[Column] = field(default_factory=list)


def _sql(node: exp.Expression) -> str:
    return node.sql(dialect=DIALECT, normalize_functions="lower")


def _unalias(node: exp.Expression) -> exp.Expression:
    return node.this if isinstance(node, exp.Alias) else node


def _is_plain_column(node: exp.Expression) -> bool:
    return isinstance(node, exp.Column)


def _is_cast_of_column(node: exp.Expression) -> bool:
    return isinstance(node, exp.Cast) and isinstance(node.this, exp.Column)


class _Resolver:
    """Maps the lower-case names sqlglot works with back to the tables' own spelling."""

    def __init__(self, schema: dict[str, dict[str, list[str]]]) -> None:
        self.tables = {
            f"{s}.{t}".lower(): f"{s}.{t}" for s, tables in schema.items() for t in tables
        }
        self.columns = {
            f"{s}.{t}".lower(): {c.lower(): c for c in cols}
            for s, tables in schema.items()
            for t, cols in tables.items()
        }

    def table(self, node: exp.Table) -> str:
        key = f"{node.db}.{node.name}".lower()
        return self.tables.get(key, key)

    def column(self, table: str, column: str) -> str:
        return self.columns.get(table.lower(), {}).get(column.lower(), column)


def _from(select: exp.Expression) -> exp.Expression | None:
    # The FROM clause is stored under "from_" in recent sqlglot versions and "from" before.
    return select.args.get("from_") or select.args.get("from")


def _main_alias(select: exp.Select) -> str:
    source = _from(select)
    if source is None:
        return ""
    return source.this.alias_or_name.lower()


def _joins(select: exp.Select) -> dict[str, str]:
    """Alias of each table or CTE joined in the outer SELECT, mapped to its join clause."""
    return {j.this.alias_or_name.lower(): _sql(j) for j in select.args.get("joins") or []}


def _main_table(tree: exp.Expression, select: exp.Select, resolver: _Resolver) -> str:
    """The base table behind the FROM clause, following CTEs (for count(*) columns)."""
    ctes = {c.alias.lower(): c.this for c in tree.find_all(exp.CTE)}
    current = select
    for _ in range(10):  # CTE chains are short; the bound only guards against cycles
        source = _from(current)
        if source is None or not isinstance(source.this, exp.Table):
            return ""
        name = source.this.name.lower()
        if source.this.db or name not in ctes:
            return resolver.table(source.this)
        current = ctes[name]
    return ""


def trace_column(name: str, tree: exp.Select, schema: dict, resolver: _Resolver) -> Column:
    root: SqlNode = lineage(name, tree, schema=schema, dialect=DIALECT)
    steps: list[Step] = []
    sources: list[list[str]] = []
    inner: list[exp.Expression] = []
    for node in root.walk():
        if isinstance(node.expression, exp.Table):
            table = resolver.table(node.expression)
            source = [table, resolver.column(table, node.name.split(".")[-1].strip('"'))]
            if source not in sources:
                sources.append(source)
            continue
        expression = _unalias(node.expression)
        inner.append(expression)
        at = "select" if node is root else node.name.split(".")[0].strip('"')
        step = Step(at, _sql(expression))
        if step not in steps:
            steps.append(step)

    # Hops through CTEs in the order the SQL defines them, so they read from source to result.
    cte_order = {c.alias.lower(): i for i, c in enumerate(tree.find_all(exp.CTE))}
    final = steps[0].sql if steps else ""
    steps = sorted(steps[1:], key=lambda s: cte_order.get(s.at.lower(), len(cte_order)))
    sources.sort()
    if not sources:
        if any(e.find(*AGGREGATES) for e in inner):
            main = _main_table(tree, tree, resolver)
            sources = [[main, "*"]] if main else []
            kind = "computed"
        else:
            kind = "constant"
    elif all(_is_plain_column(e) for e in inner):
        kind = "passed through" if sources[0][1].lower() == name.lower() else "renamed"
    elif all(_is_plain_column(e) or _is_cast_of_column(e) for e in inner):
        kind = "cast"
    else:
        kind = "computed"

    # The aliases the final SELECT reads this column through; any other than FROM is a join.
    outer_aliases = {d.name.split(".")[0].lower() for d in root.downstream if "." in d.name}
    joins = _joins(tree)
    joined = [joins[a] for a in sorted(outer_aliases) if a != _main_alias(tree) and a in joins]
    return Column(
        name=name,
        kind=kind,
        formula=final,
        sources=sources,
        steps=steps,
        joined="\n".join(joined),
    )


def _bronze_columns(table: str, header: list[str]) -> list[Column]:
    columns = [
        Column(c, "loaded", formula=c, note=f"{table}.tsv, column {c}, read as text")
        for c in header
    ]
    columns += [Column(c, "constant", note=LOAD_CONSTANTS[c]) for c in LINEAGE_COLUMNS]
    return columns


def _ref_columns(file_name: str) -> list[Column]:
    columns = []
    for c in REF_TICKER_COLUMNS:
        if c in REF_TICKER_LINEAGE:
            kind, source_field, formula = REF_TICKER_LINEAGE[c]
            columns.append(
                Column(c, kind, formula=formula, note=f"{file_name}, field {source_field}")
            )
        else:
            columns.append(Column(c, "constant", note=LOAD_CONSTANTS[c]))
    return columns


def trace_models(
    bronze_headers: dict[str, list[str]], ticker_file: str, sql_dir: Path = MODEL_SQL_DIR
) -> dict[str, list[Column]]:
    """Every table's columns with their lineage, in build order (bronze, ref, silver, gold)."""
    traced: dict[str, list[Column]] = {}
    schema: dict[str, dict[str, list[str]]] = {"bronze": {}, "ref": {}}
    for table, header in bronze_headers.items():
        traced[f"bronze.{table}"] = _bronze_columns(table, header)
        schema["bronze"][table] = [*header, *LINEAGE_COLUMNS]
    traced["ref.fund_tickers"] = _ref_columns(ticker_file)
    schema["ref"]["fund_tickers"] = list(REF_TICKER_COLUMNS)

    for model in load_models(sql_dir):
        # sqlglot wants {schema: {table: {column: type}}}; types do not matter for lineage.
        typed = {s: {t: dict.fromkeys(cols, "VARCHAR") for t, cols in ts.items()}
                 for s, ts in schema.items()}  # fmt: skip
        tree = qualify(
            sqlglot.parse_one(model.sql, read=DIALECT),
            schema=typed,
            dialect=DIALECT,
            quote_identifiers=False,
        )
        resolver = _Resolver(schema)
        names = list(tree.named_selects)
        traced[model.table] = [trace_column(n, tree, typed, resolver) for n in names]
        schema.setdefault(model.layer, {})[model.name] = names
    return traced


def engine_reads(sql_dir: Path, columns: dict[str, list[str]]) -> dict[tuple[str, str], list[str]]:
    """(table, column) -> the engine SQL files that read it.

    The engine queries also read temp tables (the portfolio), which have no schema here, so this
    looks for the column names instead of tracing: a qualified column counts when its alias is a
    model table, an unqualified one when exactly one model table in the file has that name.
    """
    reads: dict[tuple[str, str], list[str]] = {}
    for path in sorted((sql_dir / "engine").glob("*.sql")):
        tree = sqlglot.parse_one(path.read_text(encoding="utf-8"), read=DIALECT)
        aliases = {}
        for t in tree.find_all(exp.Table):
            name = f"{t.db}.{t.name}"
            if name in columns:
                aliases[t.alias_or_name.lower()] = name
        for c in tree.find_all(exp.Column):
            if c.table:
                found = [aliases[c.table.lower()]] if c.table.lower() in aliases else []
            else:
                found = [t for t in set(aliases.values()) if c.name in columns[t]]
            if len(found) == 1 and c.name in columns[found[0]]:
                files = reads.setdefault((found[0], c.name), [])
                if path.name not in files:
                    files.append(path.name)
    return reads


def build_tables(
    config: Config, sql_dir: Path = MODEL_SQL_DIR, headers: dict[str, list[str]] | None = None
) -> list[Table]:
    """The table graph without the files and the engine: bronze and ref are where it starts.
    The SEC file headers come from the raw files unless given (from the bronze tables)."""
    if headers is None:
        headers = {t: read_header(config.raw_dir / f"{t}.tsv") for t in RAW_TABLES}
    traced = trace_models(headers, config.ticker_map_path.name, sql_dir)
    graph: list[Node] = [n for n in build_graph(config, sql_dir) if n.id in traced]
    tables = []
    for n in graph:
        detail = n.detail
        if n.layer in ("bronze", "ref"):
            file_name = config.ticker_map_path.name if n.layer == "ref" else n.upstream[0]
            detail = f"loaded from {file_name}"
        sql = n.sql
        if n.layer == "bronze" and sql.startswith("-- file not found"):  # a run, without raw files
            sql = f"-- fundlens ingest loads {file_name} as delivered: every column as text"
        tables.append(Table(n.id, n.layer, n.description, sql, [], detail, columns=traced[n.id]))
        tables[-1].upstream = [u for u in n.upstream if u in traced]
    reads = engine_reads(sql_dir, {t.id: [c.name for c in t.columns] for t in tables})
    for t in tables:
        for c in t.columns:
            c.engine = reads.get((t.id, c.name), [])
    by_id = {t.id: t for t in tables}
    for t in tables:  # in build order, so every input is already placed
        t.depth = max((by_id[u].depth + 1 for u in t.upstream), default=0)
    return tables


def attach_types(tables: list[Table], database_path: Path, quarter: str) -> None:
    """Data types and row counts from the database, when it exists (reuses the table page's)."""
    nodes = [Node(t.id, t.layer, "", "", []) for t in tables]
    attach_stats(nodes, database_path, quarter)
    for t, n in zip(tables, nodes, strict=True):
        t.rows = n.rows
        types = dict(n.columns)
        for c in t.columns:
            c.type = types.get(c.name, "")


def database_columns(session: Session) -> dict[str, list[tuple[str, str]]]:
    """Columns and types of every layer table, keyed "schema.table" in lower case."""
    layers = "'bronze', 'ref', 'silver', 'gold'"
    sql = (
        "select table_schema, table_name, column_name, data_type from {where}.columns "
        f"where table_schema in ({layers}) order by table_schema, table_name, ordinal_position"
    )
    if session.backend == "databricks":  # its information_schema lives in each catalog
        rows = session.native(sql.format(where=f"{session.catalog}.information_schema"))
    else:
        rows = session.query(sql.format(where="information_schema"))
    columns: dict[str, list[tuple[str, str]]] = {}
    for schema, table, column, data_type in rows:
        columns.setdefault(f"{schema}.{table}".lower(), []).append((column, data_type))
    return columns


def attach_database(tables: list[Table], session: Session, quarter: str) -> None:
    """Types and row counts through an open session: works on DuckDB and Databricks alike."""
    columns = database_columns(session)
    for t in tables:
        found = columns.get(t.id.lower(), [])
        types = {name.lower(): data_type for name, data_type in found}
        for c in t.columns:
            c.type = types.get(c.name.lower(), "")
        if found:
            in_quarter = " where dataset_quarter = $quarter" if "dataset_quarter" in types else ""
            t.rows = session.query(
                f"select count(*) from {t.id}{in_quarter}", {"quarter": quarter}
            )[0][0]


def headers_from(session: Session) -> dict[str, list[str]]:
    """The SEC file headers, read back from the bronze tables (they keep the file's columns)."""
    columns = database_columns(session)
    extra = {c.lower() for c in LINEAGE_COLUMNS}
    return {
        t: [name for name, _ in columns[f"bronze.{t}".lower()] if name.lower() not in extra]
        for t in RAW_TABLES
    }


def check_preserved(tables: list[Table]) -> None:
    """Every source a column names must be a traced column, or the page would show dead links."""
    known = {(t.id, c.name) for t in tables for c in t.columns}
    ids = {t.id for t in tables}
    for t in tables:
        for c in t.columns:
            for table, column in c.sources:
                if (table, column) not in known and not (column == "*" and table in ids):
                    raise ValueError(f"{t.id}.{c.name} reads {table}.{column}, which is not traced")


def render(tables: list[Table], quarter: str, table_page: str | None = "lineage.html") -> str:
    env = Environment(
        loader=FileSystemLoader(TEMPLATES_DIR),
        autoescape=select_autoescape(enabled_extensions=("html", "j2")),
    )
    # "</" is escaped so SQL text can never close the <script> block that holds the data.
    data = json.dumps([asdict(t) for t in tables]).replace("</", "<\\/")
    return env.get_template("lineage_columns.html.j2").render(
        quarter=quarter, generated=date.today().isoformat(), data=data, table_page=table_page
    )


def write_column_lineage(
    config: Config, output: Path | None = None, session: Session | None = None
) -> Path:
    """The column lineage page. With a session (as in a run), everything comes from the database,
    so it works without the raw files and on Databricks; the page then has no table-page link."""
    if session is None:
        tables = build_tables(config)
    else:
        tables = build_tables(config, headers=headers_from(session))
    check_preserved(tables)
    if session is None:
        attach_types(tables, config.database_path, config.quarter)
    else:
        attach_database(tables, session, config.quarter)
    output = output or config.quarter_reports_dir / "lineage_columns.html"
    output.parent.mkdir(parents=True, exist_ok=True)
    table_page = None if session else "lineage.html"
    output.write_text(render(tables, config.quarter, table_page), encoding="utf-8")
    return output
