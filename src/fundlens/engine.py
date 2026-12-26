"""The look-through engine: what the investor owns through their funds, and how alike the funds are.

Reads only the gold layer (and the ticker map, through resolve). The set-based work is in
sql/engine/; this module runs it and returns plain dataclasses, with no formatting or HTML, so the
reports in Phase 5 and the tests use the same numbers.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import duckdb

from fundlens.resolve import ENGINE_SQL_DIR, Position, ResolvedPosition, resolve

log = logging.getLogger(__name__)

BUCKETS: tuple[str, ...] = ("equity", "cash", "derivative", "other")
STALE_AFTER_DAYS = 120
PERCENTAGE_SUM_RANGE = (Decimal(98), Decimal(102))
TOP_SHARED = 5


@dataclass(frozen=True)
class FundSummary:
    position: ResolvedPosition
    holding_rows: int
    percentage_sum: Decimal
    bucket_pct: dict[str, Decimal]  # % of the fund's net assets per bucket
    equity_issuers: dict[str, int]  # equity issuers by key type: LEI, CUSIP6, NAME

    @property
    def ticker(self) -> str:
        return self.position.ticker


@dataclass(frozen=True)
class IssuerExposure:
    issuer_key: str
    issuer_name: str
    usd: Decimal
    pct_of_portfolio: Decimal
    by_fund: dict[str, Decimal]  # ticker -> USD through that fund


@dataclass(frozen=True)
class BucketExposure:
    bucket: str
    usd: Decimal
    pct_of_portfolio: Decimal


@dataclass(frozen=True)
class SharedIssuer:
    issuer_key: str
    issuer_name: str
    weight_a: Decimal
    weight_b: Decimal


@dataclass(frozen=True)
class FundOverlap:
    fund_a: str
    fund_b: str
    overlap_pct: Decimal
    shared_count: int
    top_shared: list[SharedIssuer] = field(default_factory=list)


@dataclass(frozen=True)
class KeyConflict:
    issuer_name: str
    cusip6: str
    lei_count: int
    top_lei_share_pct: float
    usd: Decimal
    funds: str


@dataclass(frozen=True)
class Finding:
    ticker: str
    severity: str  # error: the fund is left out; warning: included, but check it
    code: str
    message: str


@dataclass(frozen=True)
class LookThrough:
    quarter: str
    total_usd: Decimal
    reference_date: date | None  # latest report date in the data set; staleness is measured from it
    positions: list[ResolvedPosition]
    funds: list[FundSummary]
    buckets: list[BucketExposure]
    issuers: list[IssuerExposure]
    overlaps: list[FundOverlap]
    key_conflicts: list[KeyConflict]
    findings: list[Finding]


def _run(con: duckdb.DuckDBPyConnection, name: str, quarter: str) -> list[tuple]:
    sql = (ENGINE_SQL_DIR / name).read_text(encoding="utf-8")
    return con.execute(sql, {"quarter": quarter}).fetchall()


def _pct(part: Decimal, total: Decimal) -> Decimal:
    return part * 100 / total if total else Decimal(0)


def _fund_summaries(
    con: duckdb.DuckDBPyConnection, looked_through: list[ResolvedPosition], quarter: str
) -> list[FundSummary]:
    rows = {r[0]: r[1:] for r in _run(con, "02_fund_summary.sql", quarter)}
    summaries = []
    for p in looked_through:
        holding_rows, pct_sum, eq, cash, deriv, other, n_lei, n_cusip, n_name = rows.get(
            p.ticker, (0, Decimal(0), 0, 0, 0, 0, 0, 0, 0)
        )
        summaries.append(
            FundSummary(
                p,
                holding_rows,
                pct_sum,
                dict(zip(BUCKETS, (eq, cash, deriv, other), strict=True)),
                {"LEI": n_lei, "CUSIP6": n_cusip, "NAME": n_name},
            )
        )
    return summaries


def _issuers(con: duckdb.DuckDBPyConnection, quarter: str, total: Decimal) -> list[IssuerExposure]:
    grouped: dict[str, tuple[str, Decimal, dict[str, Decimal]]] = {}
    for key, name, ticker, usd, issuer_usd in _run(con, "03_exposure.sql", quarter):
        # setdefault returns the existing entry or inserts this one; rows arrive sorted by size,
        # and dicts keep insertion order, so the result stays sorted.
        grouped.setdefault(key, (name, issuer_usd, {}))[2][ticker] = usd
    return [
        IssuerExposure(key, name, usd, _pct(usd, total), by_fund)
        for key, (name, usd, by_fund) in grouped.items()
    ]


def _buckets(
    con: duckdb.DuckDBPyConnection,
    quarter: str,
    total: Decimal,
    looked_through_usd: Decimal,
) -> list[BucketExposure]:
    usd = {b: Decimal(0) for b in BUCKETS}
    usd.update(dict(_run(con, "04_buckets.sql", quarter)))
    # Fund weights sum to about 100.1-100.5 % of net assets (cash collateral is offset by a
    # liability), so the residual is shown as its own line and the buckets add up to the total.
    usd["net other assets"] = looked_through_usd - sum(usd.values())
    usd["not looked through"] = total - looked_through_usd
    return [BucketExposure(b, v, _pct(v, total)) for b, v in usd.items()]


def _overlaps(con: duckdb.DuckDBPyConnection, quarter: str) -> list[FundOverlap]:
    shared: dict[tuple[str, str], list[SharedIssuer]] = {}
    for a, b, key, name, wa, wb in _run(con, "06_overlap_top_shared.sql", quarter):
        shared.setdefault((a, b), []).append(SharedIssuer(key, name, wa, wb))
    return [
        FundOverlap(a, b, pct, n, shared.get((a, b), []))
        for a, b, pct, n in _run(con, "05_overlap.sql", quarter)
    ]


def _findings(
    positions: list[ResolvedPosition],
    funds: list[FundSummary],
    quarter: str,
    reference_date: date | None,
) -> list[Finding]:
    findings = []
    for p in positions:
        if p.status == "unknown_ticker":
            findings.append(
                Finding(
                    p.ticker,
                    "error",
                    "unknown_ticker",
                    f"{p.ticker} is not in the SEC ticker map; left out",
                )
            )
        elif p.status == "no_filing":
            findings.append(
                Finding(
                    p.ticker,
                    "error",
                    "no_filing",
                    f"series {p.series_id} has no N-PORT filing in {quarter}; left out",
                )
            )
    low, high = PERCENTAGE_SUM_RANGE
    for f in funds:
        as_of = f.position.filing.report_date
        if reference_date and as_of < reference_date - timedelta(days=STALE_AFTER_DAYS):
            findings.append(
                Finding(
                    f.ticker,
                    "warning",
                    "stale",
                    f"holdings as of {as_of:%d %b %Y}, more than "
                    f"{STALE_AFTER_DAYS} days before {reference_date:%d %b %Y}",
                )
            )
        if not low <= f.percentage_sum <= high:
            findings.append(
                Finding(
                    f.ticker,
                    "warning",
                    "percentage_sum",
                    f"holdings sum to {f.percentage_sum:.2f} % of net assets, "
                    f"outside {low}-{high} %",
                )
            )
    return findings


def look_through(database_path: Path, portfolio: list[Position], quarter: str) -> LookThrough:
    total = sum((p.amount_usd for p in portfolio), Decimal(0))
    with duckdb.connect(str(database_path), read_only=True) as con:
        positions = resolve(con, portfolio, quarter)
        looked_through = [p for p in positions if p.status == "ok"]
        con.execute(
            "create or replace temp table portfolio_fund "
            "(ticker varchar, amount_usd decimal(18, 2), series_id varchar)"
        )
        if looked_through:
            con.executemany(
                "insert into portfolio_fund values (?, ?, ?)",
                [(p.ticker, p.amount_usd, p.series_id) for p in looked_through],
            )
        reference_date = con.execute(
            "select max(report_date) from gold.latest_filing where dataset_quarter = ?", [quarter]
        ).fetchone()[0]
        looked_through_usd = sum((p.amount_usd for p in looked_through), Decimal(0))
        funds = _fund_summaries(con, looked_through, quarter)
        result = LookThrough(
            quarter=quarter,
            total_usd=total,
            reference_date=reference_date,
            positions=positions,
            funds=funds,
            buckets=_buckets(con, quarter, total, looked_through_usd),
            issuers=_issuers(con, quarter, total),
            overlaps=_overlaps(con, quarter),
            key_conflicts=[KeyConflict(*r) for r in _run(con, "07_cusip6_conflicts.sql", quarter)],
            findings=_findings(positions, funds, quarter, reference_date),
        )
    log.info(
        "%d of %d funds looked through, %d issuers, %d findings",
        len(looked_through),
        len(positions),
        len(result.issuers),
        len(result.findings),
    )
    return result
