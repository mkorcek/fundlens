"""Write a clickable lineage page: source files -> bronze -> silver -> gold.

The graph is derived, not drawn by hand:
- source files and bronze tables come from ingest's table list and its load statements,
- each silver and gold model's inputs are the tables its SQL file names (schema.table),
- columns and row counts are read from the database when it exists.
So the page stays right when a model changes; rerun `fundlens lineage` to refresh it.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

import duckdb
from jinja2 import Environment, FileSystemLoader, select_autoescape

from fundlens.config import Config
from fundlens.ingest import (
    LINEAGE_COLUMNS,
    RAW_TABLES,
    bronze_insert_sql,
    read_header,
    ticker_map_insert_sql,
)
from fundlens.transform import MODEL_SQL_DIR, load_models

TEMPLATES_DIR = Path(__file__).parent / "templates"
LAYER_SCHEMAS = ("bronze", "ref", "silver", "gold")
# schema.table or schema."TABLE"; \2 makes the closing quote match the opening one.
TABLE_REF = re.compile(r"\b(bronze|ref|silver|gold)\.(\"?)([A-Za-z_][A-Za-z0-9_]*)\2")


@dataclass
class Node:
    id: str
    layer: str  # source, bronze, ref, silver, gold or engine
    description: str
    sql: str
    upstream: list[str]
    detail: str = ""
    columns: list[tuple[str, str]] = field(default_factory=list)
    rows: int | None = None
    depth: int = 0


def model_dependencies(sql: str) -> list[str]:
    """Tables a model reads, in order of first mention, ignoring comments."""
    code = "\n".join(line.split("--", 1)[0] for line in sql.splitlines())
    found: list[str] = []
    for schema, _, table in TABLE_REF.findall(code):
        name = f"{schema}.{table}"
        if name not in found:
            found.append(name)
    return found


def _comment_header(sql: str) -> str:
    lines = []
    for line in sql.splitlines():
        if not line.startswith("--"):
            break
        lines.append(line[2:].strip())
    text = " ".join(lines).removeprefix("model:").strip()
    return text[:1].upper() + text[1:]


def _readable(sql: str) -> str:
    """Line breaks before the main clauses of a generated one-line statement."""
    for keyword in (" select ", " from "):
        sql = sql.replace(keyword, "\n" + keyword.strip() + " ")
    return sql


def build_graph(config: Config, sql_dir: Path = MODEL_SQL_DIR) -> list[Node]:
    nodes: list[Node] = []
    for table in RAW_TABLES:
        path = config.raw_dir / f"{table}.tsv"
        size = f", {path.stat().st_size / 1e6:,.0f} MB" if path.exists() else " (not found)"
        nodes.append(
            Node(
                f"{table}.tsv",
                "source",
                "N-PORT file as delivered by the SEC.",
                "",
                [],
                detail=f"{path}{size}",
            )
        )
        sql = (
            "-- fundlens ingest deletes the quarter's rows, then runs:\n"
            + _readable(bronze_insert_sql(table, path, read_header(path)))
            if path.exists()
            else "-- file not found, so the load statement cannot be shown"
        )
        nodes.append(
            Node(
                f"bronze.{table}",
                "bronze",
                "The file's columns as delivered, all VARCHAR, plus the lineage columns "
                + ", ".join(LINEAGE_COLUMNS)
                + ". The row count must equal the file's line count.",
                sql,
                [f"{table}.tsv"],
            )
        )
    ticker_file = config.ticker_map_path
    nodes.append(
        Node(
            ticker_file.name,
            "source",
            "SEC ticker map: ticker, class, series, CIK.",
            "",
            [],
            detail=str(ticker_file),
        )
    )
    nodes.append(
        Node(
            "ref.fund_tickers",
            "ref",
            "Ticker to series map: one snapshot per quarter, taken when the quarter is loaded.",
            "-- fundlens ingest deletes the quarter's snapshot, then runs:\n"
            + _readable(ticker_map_insert_sql(ticker_file)),
            [ticker_file.name],
        )
    )
    for model in load_models(sql_dir):
        nodes.append(
            Node(
                model.table,
                model.layer,
                _comment_header(model.sql),
                model.sql,
                model_dependencies(model.sql),
            )
        )
    engine_sql = sorted((sql_dir / "engine").glob("*.sql"))
    if engine_sql:
        nodes.append(
            Node("portfolio.csv", "source", "The investor's funds: ticker,amount_usd.", "", [])
        )
        texts = [f"-- {p.name}\n{p.read_text(encoding='utf-8').strip()}" for p in engine_sql]
        upstream = ["portfolio.csv"]
        for text in texts:
            upstream += [t for t in model_dependencies(text) if t not in upstream]
        nodes.append(
            Node(
                "fundlens run",
                "engine",
                "The look-through engine: resolves the portfolio's tickers, computes exposure by "
                "company, asset buckets and fund overlap, and writes the HTML reports. Its SQL is "
                "in sql/engine/; the portfolio is loaded into temp tables first.",
                "\n\n".join(texts),
                upstream,
            )
        )
    _set_depths(nodes)
    return nodes


def _set_depths(nodes: list[Node]) -> None:
    """Depth = longest path from a source file; it becomes the node's column on the page."""
    by_id = {n.id: n for n in nodes}
    missing = {u for n in nodes for u in n.upstream if u not in by_id}
    if missing:
        raise ValueError(f"models read tables that nothing builds: {sorted(missing)}")
    for n in nodes:  # nodes come in build order, so every input is already placed
        n.depth = max((by_id[u].depth + 1 for u in n.upstream), default=0)


MERMAID_LAYERS = (
    ("source", "SEC files"),
    ("bronze", "bronze: as delivered"),
    ("ref", "ref"),
    ("silver", "silver: typed and cleaned"),
    ("gold", "gold: what the engine reads"),
    ("engine", "engine and reports"),
)
MERMAID_COLOURS = {
    "source": "#eef0f2,stroke:#6b7680",
    "bronze": "#f6e7da,stroke:#a8662f",
    "ref": "#dcf0ee,stroke:#2f8a83",
    "silver": "#e8ecf0,stroke:#6f7f8f",
    "gold": "#f7eccb,stroke:#b38b12",
    "engine": "#ece4f6,stroke:#7a4fb5",
}


def mermaid(nodes: list[Node]) -> str:
    """The same graph as a Mermaid flowchart, for the README (GitHub renders it)."""
    ids = {n.id: f"n{i}" for i, n in enumerate(nodes)}
    lines = ["flowchart LR"]
    for layer, title in MERMAID_LAYERS:
        members = [n for n in nodes if n.layer == layer]
        if not members:
            continue
        lines.append(f'  subgraph {layer}["{title}"]')
        lines += [f'    {ids[n.id]}["{n.id}"]:::{layer}' for n in members]
        lines.append("  end")
    lines += [f"  {ids[u]} --> {ids[n.id]}" for n in nodes for u in n.upstream]
    lines += [f"  classDef {layer} fill:{style}" for layer, style in MERMAID_COLOURS.items()]
    return "\n".join(lines)


def attach_stats(nodes: list[Node], database_path: Path, quarter: str) -> None:
    if not database_path.exists():
        return
    with duckdb.connect(str(database_path), read_only=True) as con:
        for n in nodes:
            if n.layer not in LAYER_SCHEMAS:
                continue
            schema, table = n.id.split(".", 1)
            n.columns = [
                (r[0], r[1])
                for r in con.execute(
                    "select column_name, data_type from information_schema.columns "
                    "where table_schema = ? and table_name = ? order by ordinal_position",
                    [schema, table],
                ).fetchall()
            ]
            if not n.columns:
                continue
            target = f'{schema}."{table}"'
            if any(c == "dataset_quarter" for c, _ in n.columns):
                n.rows = con.execute(
                    f"select count(*) from {target} where dataset_quarter = ?", [quarter]
                ).fetchone()[0]
            else:
                n.rows = con.execute(f"select count(*) from {target}").fetchone()[0]


def render(nodes: list[Node], quarter: str) -> str:
    env = Environment(
        loader=FileSystemLoader(TEMPLATES_DIR),
        autoescape=select_autoescape(enabled_extensions=("html", "j2")),
    )
    # "</" is escaped so SQL text can never close the <script> block that holds the data.
    data = json.dumps([asdict(n) for n in nodes]).replace("</", "<\\/")
    return env.get_template("lineage.html.j2").render(
        quarter=quarter, generated=date.today().isoformat(), data=data
    )


def write_lineage(config: Config, output: Path | None = None) -> Path:
    nodes = build_graph(config)
    if config.backend == "duckdb":  # row counts come from the local database only
        attach_stats(nodes, config.database_path, config.quarter)
    output = output or config.quarter_reports_dir / "lineage.html"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render(nodes, config.quarter), encoding="utf-8")
    return output
