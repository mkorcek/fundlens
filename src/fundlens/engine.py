"""The look-through engine: what the investor owns through their funds, and how alike the funds are.

Reads only the gold layer (and the ticker map, through resolve). The set-based work is in
sql/engine/; this module runs it and returns plain dataclasses, with no formatting or HTML, so the
reports in Phase 5 and the tests use the same numbers.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from fundlens.backend import DuckDBBackend, Session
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


NO_LEI = "no LEI (CUSIP match)"
UNNAMED = "Unnamed company"
# What must not reach a reader: our CUSIP6 key, or a CUSIP that a fund filed in the name field.
CUSIP_TEXT = re.compile(r"CUSIP6:.*|[0-9]{3}[0-9A-Z]{5}[0-9]", re.IGNORECASE)


def public_name(name: str) -> str:
    """The company's name for a reader. CUSIPs are licensed, so one in its place is not shown."""
    return UNNAMED if CUSIP_TEXT.fullmatch(name.strip()) else name


@dataclass(frozen=True)
class IssuerExposure:
    issuer_key: str
    issuer_name: str
    usd: Decimal
    pct_of_portfolio: Decimal
    by_fund: dict[str, Decimal]  # ticker -> USD through that fund
    weights: dict[str, Decimal]  # ticker -> the company's % of that fund's net assets

    @property
    def public_key(self) -> str:
        """The key for a reader: the LEI or the name, but never CUSIP characters."""
        if self.issuer_key.startswith("CUSIP6:"):
            return NO_LEI
        kind, separator, name = self.issuer_key.partition(":")
        return f"{kind}:{public_name(name)}" if separator else self.issuer_key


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


def _run(con: Session, name: str, quarter: str) -> list[tuple]:
    sql = (ENGINE_SQL_DIR / name).read_text(encoding="utf-8")
    return con.query(sql, {"quarter": quarter})


def percent(part: Decimal, total: Decimal) -> Decimal:
    return part * 100 / total if total else Decimal(0)


def _fund_summaries(
    con: Session, looked_through: list[ResolvedPosition], quarter: str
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


def _issuers(con: Session, quarter: str, total: Decimal) -> list[IssuerExposure]:
    grouped: dict[str, IssuerExposure] = {}
    for key, name, ticker, weight, usd, issuer_usd in _run(con, "03_exposure.sql", quarter):
        # setdefault returns the existing entry or inserts this one; rows arrive sorted by size,
        # and dicts keep insertion order, so the result stays sorted.
        issuer = grouped.setdefault(
            key,
            IssuerExposure(key, public_name(name), issuer_usd, percent(issuer_usd, total), {}, {}),
        )
        issuer.by_fund[ticker] = usd
        issuer.weights[ticker] = weight
    return list(grouped.values())


def _buckets(
    con: Session,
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
    return [BucketExposure(b, v, percent(v, total)) for b, v in usd.items()]


def _overlaps(con: Session, quarter: str) -> list[FundOverlap]:
    shared: dict[tuple[str, str], list[SharedIssuer]] = {}
    for a, b, key, name, wa, wb in _run(con, "06_overlap_top_shared.sql", quarter):
        shared.setdefault((a, b), []).append(SharedIssuer(key, public_name(name), wa, wb))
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


def _load_funds(con: Session, looked_through: list[ResolvedPosition]) -> None:
    """The temporary table that the SQL in sql/engine/ joins the fund weights to."""
    con.temp_table(
        "portfolio_fund",
        [("ticker", "varchar"), ("amount_usd", "decimal(18, 2)"), ("series_id", "varchar")],
        [(p.ticker, p.amount_usd, p.series_id) for p in looked_through],
    )


def look_up_fund(
    con: Session, ticker: str, quarter: str
) -> tuple[ResolvedPosition, list[IssuerExposure]]:
    """One fund on its own, for $1: whether it is known, and its companies with their weights.

    For a what-if with a fund outside the portfolio: only the two queries that needs, not a run.
    """
    amount = Decimal(1)
    (position,) = resolve(con, [Position(ticker, amount)], quarter)
    if position.status != "ok":
        return position, []
    _load_funds(con, [position])
    return position, _issuers(con, quarter, amount)


def look_through(source: Path | Session, portfolio: list[Position], quarter: str) -> LookThrough:
    """Look through the portfolio. source is a DuckDB file (dev) or an open session (any env)."""
    if isinstance(source, Path):
        with DuckDBBackend(source).session(read_only=True) as session:
            return look_through(session, portfolio, quarter)
    con = source
    total = sum((p.amount_usd for p in portfolio), Decimal(0))
    positions = resolve(con, portfolio, quarter)
    looked_through = [p for p in positions if p.status == "ok"]
    _load_funds(con, looked_through)
    reference_date = con.query(
        "select max(report_date) from gold.latest_filing where dataset_quarter = $quarter",
        {"quarter": quarter},
    )[0][0]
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
        key_conflicts=[
            KeyConflict(public_name(name), *rest)
            for name, *rest in _run(con, "07_cusip6_conflicts.sql", quarter)
        ],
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
