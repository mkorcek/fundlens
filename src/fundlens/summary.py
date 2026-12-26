"""Plain-text summary of a look-through, for the terminal. The HTML reports come in Phase 5."""

from __future__ import annotations

from decimal import Decimal

from fundlens.engine import LookThrough
from fundlens.report import pct, usd

TOP_ISSUERS = 10


def _usd(value: Decimal) -> str:
    return usd(value)


def _table(header: list[str], rows: list[list[str]], right: set[int]) -> list[str]:
    widths = [max(len(str(x)) for x in col) for col in zip(header, *rows, strict=True)]

    def line(cells: list[str]) -> str:
        return "  ".join(
            c.rjust(w) if i in right else c.ljust(w)
            for i, (c, w) in enumerate(zip(cells, widths, strict=True))
        ).rstrip()

    return [line(header), line(["-" * w for w in widths]), *(line(r) for r in rows)]


def format_summary(result: LookThrough) -> str:
    out = [
        f"Portfolio {_usd(result.total_usd)} in {len(result.positions)} funds, "
        f"N-PORT {result.quarter}",
        "",
        "Funds",
    ]
    out += _table(
        ["ticker", "amount", "series", "as of", "rows", "sum %", "fund"],
        [
            [
                f.ticker,
                _usd(f.position.amount_usd),
                f.position.series_id or "",
                f"{f.position.filing.report_date:%d %b %Y}",
                f"{f.holding_rows:,}",
                f"{f.percentage_sum:.2f}",
                f.position.filing.series_name,
            ]
            for f in result.funds
        ],
        right={1, 4, 5},
    )
    out += ["", "Buckets"]
    out += _table(
        ["bucket", "USD", "% of portfolio"],
        [[b.bucket, _usd(b.usd), pct(b.pct_of_portfolio)] for b in result.buckets],
        right={1, 2},
    )
    tickers = [f.ticker for f in result.funds]
    out += ["", f"Top {TOP_ISSUERS} companies (of {len(result.issuers):,})"]
    out += _table(
        ["#", "company", "USD", "%", *tickers],
        [
            [
                str(i),
                x.issuer_name,
                _usd(x.usd),
                f"{x.pct_of_portfolio:.2f}",
                *(f"{x.by_fund[t]:,.2f}" if t in x.by_fund else "" for t in tickers),
            ]
            for i, x in enumerate(result.issuers[:TOP_ISSUERS], 1)
        ],
        right={0, 2, 3, *range(4, 4 + len(tickers))},
    )
    out += ["", "Overlap (equity, % of net assets)"]
    out += _table(
        ["funds", "overlap %", "shared", "top shared"],
        [
            [
                f"{o.fund_a}-{o.fund_b}",
                f"{o.overlap_pct:.1f}",
                str(o.shared_count),
                ", ".join(s.issuer_name for s in o.top_shared[:3]),
            ]
            for o in result.overlaps
        ],
        right={1, 2},
    )
    out += ["", "Findings"]
    out += [f"  {f.severity:<7} {f.ticker:<6} {f.message}" for f in result.findings] or ["  none"]
    return "\n".join(out)
