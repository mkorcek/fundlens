"""Read the investor's portfolio and resolve each ticker to an SEC series and its filing.

A ticker that is not in the SEC ticker map, or whose series has no filing in the quarter, is not
an error that stops the run: it comes back with a status, so the data quality report can show it
and the rest of the portfolio is still looked through.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from fundlens.backend import Session
from fundlens.config import PROJECT_ROOT

ENGINE_SQL_DIR = PROJECT_ROOT / "sql" / "engine"
PORTFOLIO_COLUMNS = ["ticker", "amount_usd"]
CENT = Decimal("0.01")
TICKER_CHARS = r"[A-Za-z0-9.\-]+"  # what a ticker may consist of, however it is entered


class PortfolioError(ValueError):
    """The portfolio file cannot be read as ticker,amount_usd rows."""


@dataclass(frozen=True)
class Position:
    ticker: str
    amount_usd: Decimal


@dataclass(frozen=True)
class FundFiling:
    series_id: str
    series_name: str
    accession_number: str
    cik: str
    sub_type: str
    report_date: date
    net_assets: Decimal


@dataclass(frozen=True)
class ResolvedPosition:
    ticker: str
    amount_usd: Decimal
    series_id: str | None  # None: ticker not in the SEC ticker map
    filing: FundFiling | None  # None: no filing for the series in this quarter

    @property
    def status(self) -> str:
        if self.series_id is None:
            return "unknown_ticker"
        if self.filing is None:
            return "no_filing"
        return "ok"


def is_ticker(text: str) -> bool:
    """Whether the text can be a ticker: letters, digits, dots and hyphens only."""
    return re.fullmatch(TICKER_CHARS, text) is not None


def read_portfolio(path: Path) -> list[Position]:
    with path.open(newline="", encoding="utf-8-sig") as handle:  # -sig drops an Excel BOM
        return parse_portfolio(handle.read(), path.name)


def parse_portfolio(text: str, name: str = "portfolio") -> list[Position]:
    """Positions from ticker,amount_usd CSV text; name is used in error messages."""

    class _Named:  # error messages below say "{path.name}", as they did for files
        def __init__(self, n: str) -> None:
            self.name = n

    path = _Named(name)
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    header = [c.strip().lower() for c in rows[0]] if rows else []
    if header != PORTFOLIO_COLUMNS:
        raise PortfolioError(f"{path.name}: header must be ticker,amount_usd, got {header}")
    positions: list[Position] = []
    for line, row in enumerate(rows[1:], start=2):  # line 1 is the header
        if not any(cell.strip() for cell in row):
            continue  # blank line
        if len(row) != 2:
            raise PortfolioError(f"{path.name} line {line}: expected 2 values, got {len(row)}")
        ticker, raw_amount = row[0].strip().upper(), row[1].strip().replace(",", "")
        if not ticker:
            raise PortfolioError(f"{path.name} line {line}: empty ticker")
        if not is_ticker(ticker):
            raise PortfolioError(
                f"{path.name} line {line}: ticker {ticker!r} may only have letters, digits, "
                "dots and hyphens"
            )
        try:
            amount = Decimal(raw_amount).quantize(CENT, rounding=ROUND_HALF_UP)
        except InvalidOperation:
            raise PortfolioError(
                f"{path.name} line {line}: amount {raw_amount!r} is not a number"
            ) from None  # "from None" hides the internal decimal error from the message
        if not amount.is_finite() or amount <= 0:
            raise PortfolioError(f"{path.name} line {line}: amount must be positive")
        positions.append(Position(ticker, amount))
    if not positions:
        raise PortfolioError(f"{path.name}: no positions")
    tickers = [p.ticker for p in positions]
    if duplicates := sorted({t for t in tickers if tickers.count(t) > 1}):
        raise PortfolioError(f"{path.name}: tickers listed more than once: {duplicates}")
    return positions


# One fund per typed line: a ticker, then an amount, split by a comma, semicolon, tab or spaces.
# The amount may carry a "$" and thousands commas: "VOO, $10,000.50".
TYPED_LINE = re.compile(rf"^({TICKER_CHARS})\s*[,;\s]\s*\$?\s*([0-9][0-9,]*(?:\.[0-9]+)?)$")


def parse_typed_portfolio(text: str, name: str = "the text") -> list[Position]:
    """Positions typed or pasted one per line ("VOO 10000"); a ticker,amount_usd header may lead."""
    csv_lines = [",".join(PORTFOLIO_COLUMNS)]  # rewritten as CSV for parse_portfolio
    for number, line in enumerate(text.lstrip("\ufeff").splitlines(), start=1):
        stripped = line.strip()
        is_header = re.sub(r"\s", "", stripped.lower()) == ",".join(PORTFOLIO_COLUMNS)
        if not stripped or (is_header and len(csv_lines) == 1):
            continue
        match = TYPED_LINE.match(stripped)
        if not match:
            raise PortfolioError(
                f"{name} line {number}: expected a ticker and an amount, such as VOO 10000, "
                f"got {stripped!r}"
            )
        if Decimal(match[2].replace(",", "")) <= 0:
            raise PortfolioError(f"{name} line {number}: amount must be positive")
        csv_lines.append(f'{match[1]},"{match[2]}"')
    return parse_portfolio("\n".join(csv_lines), name)


def resolve(session: Session, positions: list[Position], quarter: str) -> list[ResolvedPosition]:
    """Resolve tickers set-based: positions go into a temp table that the SQL joins."""
    session.temp_table(
        "portfolio_position",
        [("position_no", "integer"), ("ticker", "varchar"), ("amount_usd", "decimal(18, 2)")],
        [(i, p.ticker, p.amount_usd) for i, p in enumerate(positions)],
    )
    sql = (ENGINE_SQL_DIR / "01_resolve.sql").read_text(encoding="utf-8")
    resolved = []
    for row in session.query(sql, {"quarter": quarter}):
        _, ticker, amount, series_id, *filing = row  # * collects the remaining columns
        has_filing = filing[1] is not None
        resolved.append(
            ResolvedPosition(
                ticker, amount, series_id, FundFiling(series_id, *filing) if has_filing else None
            )
        )
    return resolved
