"""The published data file: one small DuckDB file with what the web app reads, and nothing more.

``fundlens export`` writes it from DuckDB (dev) or Databricks (prod); the hosted app downloads it.
The file is public, and CUSIP codes are licensed, so none may be in it:
- a key ``CUSIP6:<prefix>`` becomes ``CUSIP6:#<number>``. The numbers follow the companies' names,
  so they say nothing about the prefix. Matching between funds is unchanged;
- a CUSIP or ISIN that a fund typed into a company's name is replaced by "(code)";
- the file is read back at the end, and deleted if a code is still found.

The full rows only ever go through a temporary file: DuckDB does not wipe deleted rows, so they
must not be written to the published file at all, not even for a moment.
"""

from __future__ import annotations

import logging
import re
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from fundlens.backend import Session
from fundlens.column_lineage import write_column_lineage
from fundlens.config import PROJECT_ROOT, Config
from fundlens.engine import CUSIP_TEXT, UNNAMED

log = logging.getLogger(__name__)

EXPORT_SQL_DIR = PROJECT_ROOT / "sql" / "export"
FILE_NAME = "fundlens.duckdb"
TABLES = ("fund_issuer_weight", "latest_filing", "cusip6_conflict", "fund_tickers")
HIDDEN = "(code)"
TOKEN = re.compile(r"[0-9A-Za-z]+")


class ExportError(RuntimeError):
    """The data file cannot be written, or must not be published as it is."""


@dataclass(frozen=True)
class ExportResult:
    path: Path
    quarter: str
    companies: int
    bytes: int


def is_cusip(text: str) -> bool:
    """Nine characters whose last one is the right CUSIP check digit."""
    if not re.fullmatch(r"[0-9A-Z]{8}[0-9]", text):
        return False
    total = 0
    for i, char in enumerate(text[:8]):
        value = int(char, 36) * (2 if i % 2 else 1)  # base 36: 0-9, then A = 10 ... Z = 35
        total += value // 10 + value % 10
    return (10 - total % 10) % 10 == int(text[8])


def is_isin(text: str) -> bool:
    """A country code, nine characters and the right check digit (Luhn, letters as numbers)."""
    if not re.fullmatch(r"[A-Z]{2}[0-9A-Z]{9}[0-9]", text):
        return False
    digits = "".join(str(int(char, 36)) for char in text)
    total = 0
    for i, digit in enumerate(reversed(digits)):
        value = int(digit) * (2 if i % 2 else 1)
        total += value // 10 + value % 10
    return total % 10 == 0


def without_codes(name: str) -> str:
    """The name with every CUSIP and ISIN in it replaced."""
    if CUSIP_TEXT.fullmatch(name.strip()):
        return UNNAMED

    def hide(match: re.Match[str]) -> str:
        word = match[0].upper()
        return HIDDEN if is_cusip(word) or is_isin(word) else match[0]

    return TOKEN.sub(hide, name)


def public_companies(companies: Iterable[tuple[str, str]]) -> list[tuple[str, str, str]]:
    """(key, public key, public name) per company; two companies never share a public key."""
    rows = []
    # Sorted by name, so the number of a key does not give away where its prefix sorts.
    for number, (key, name) in enumerate(sorted(companies, key=lambda c: (c[1], c[0])), start=1):
        kind, separator, rest = key.partition(":")
        public = key
        if kind == "CUSIP6":
            public = f"CUSIP6:#{number}"
        elif separator and (clean := without_codes(rest)) != rest:
            public = f"{kind}:{clean} #{number}"
        rows.append((key, public, without_codes(name)))
    return rows


def newest_quarter(session: Session) -> str:
    quarter = session.query("select max(dataset_quarter) from gold.latest_filing")[0][0]
    if quarter is None:
        raise ExportError("no quarter has been built yet: run ingest and model first")
    return quarter


def codes_left(path: Path) -> list[str]:
    """Every text in the file that is, or holds, a CUSIP or an ISIN. Must be empty."""
    import duckdb

    with duckdb.connect(str(path), read_only=True) as con:
        texts = con.execute(
            "select distinct issuer_key from gold.fund_issuer_weight "
            "union select distinct issuer_name from gold.fund_issuer_weight "
            "union select distinct 'CUSIP6:' || cusip6 from gold.cusip6_conflict "
            "union select distinct series_name from gold.latest_filing"
        ).fetchall()
    return [
        text
        for (text,) in texts
        if text and ((text.startswith("CUSIP6:") and text[7] != "#") or has_code(text))
    ]


def has_code(text: str) -> bool:
    return any(is_cusip(word) or is_isin(word) for word in TOKEN.findall(text.upper()))


def write_export(
    config: Config, session: Session, output: Path, quarter: str | None = None
) -> ExportResult:
    """Write the data file for one quarter (default: the newest one that is built)."""
    import duckdb

    quarter = quarter or newest_quarter(session)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        work = Path(folder)
        page = write_column_lineage(
            replace(config, quarter=quarter), work / "lineage_columns.html", session
        ).read_text(encoding="utf-8")
        target = work / FILE_NAME
        with duckdb.connect(str(work / "full.duckdb")) as con:
            for table in TABLES:
                sql = (EXPORT_SQL_DIR / f"{table}.sql").read_text(encoding="utf-8")
                rows = 0
                for batch in session.arrow_batches(sql, {"quarter": quarter}):
                    con.register("batch", batch)
                    verb = f"insert into {table}" if rows else f"create table {table} as"
                    con.execute(f"{verb} select * from batch")
                    rows += batch.num_rows
                if not rows:
                    raise ExportError(f"{table} has no rows for {quarter}")
                log.info("read %s  %s rows", table, f"{rows:,}")
            companies = _publish(con, target, quarter, page)
        if left := codes_left(target):
            raise ExportError(f"{len(left)} texts still hold a CUSIP or ISIN; nothing was written")
        target.replace(output)  # in one step: never a half-written file under the final name
    return ExportResult(output, quarter, companies, output.stat().st_size)


def _publish(con, target: Path, quarter: str, page: str) -> int:
    companies = con.execute(
        "select distinct issuer_key, issuer_name from fund_issuer_weight "
        "where issuer_key <> 'TOTAL'"
    ).fetchall()
    import pyarrow as pa

    keys, public_keys, names = zip(*public_companies(companies), strict=True)
    con.register(
        "company", pa.table({"issuer_key": keys, "public_key": public_keys, "public_name": names})
    )
    con.execute(f"attach '{str(target).replace(chr(39), chr(39) * 2)}' as published")
    for schema in ("ref", "gold", "app"):
        con.execute(f"create schema published.{schema}")
    # Sorted by fund, so DuckDB skips nearly the whole table when it reads a few funds.
    con.execute(
        "create table published.gold.fund_issuer_weight as "
        "select w.dataset_quarter, w.series_id, "
        "coalesce(c.public_key, w.issuer_key) as issuer_key, "
        "coalesce(c.public_name, w.issuer_name) as issuer_name, w.asset_bucket, w.weight_pct, "
        "w.holding_rows from fund_issuer_weight w "
        "left join company c on c.issuer_key = w.issuer_key "
        "order by w.series_id, w.asset_bucket, 3"
    )
    con.execute(
        "create table published.gold.cusip6_conflict as "
        "select x.dataset_quarter, substr(c.public_key, 8) as cusip6, x.lei_count, x.prefix_rows, "
        "x.top_lei_rows from cusip6_conflict x "
        "join company c on c.issuer_key = 'CUSIP6:' || x.cusip6 order by 2"
    )
    con.execute("create table published.gold.latest_filing as select * from latest_filing")
    con.execute("create table published.ref.fund_tickers as select * from fund_tickers")
    con.execute("create table published.app.lineage_page (dataset_quarter varchar, html varchar)")
    con.execute("insert into published.app.lineage_page values (?, ?)", [quarter, page])
    con.execute("detach published")
    return len(companies)
