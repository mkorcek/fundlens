"""Recognise the fund behind what a user types: a ticker, an ISIN or a name.

Everything ends as a ticker, so the look-through and the reports work as they always did.
- A ticker of the quarter's ticker list always wins, and is certain.
- An ISIN is looked up (fundlens.openfigi) and is certain when it leads to a ticker in the list.
- A name is only ever a suggestion, best match first; the user confirms it.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from fundlens.backend import Session
from fundlens.identifiers import ISIN_FORM, is_isin
from fundlens.openfigi import Security
from fundlens.resolve import ENGINE_SQL_DIR, PORTFOLIO_COLUMNS, PortfolioError

# Words that most fund names have or that people add or drop, so they say nothing about which fund
# it is. "s" and "p" are what is left of "S&P": "Vanguard S&P 500 ETF" files as "Vanguard 500".
COMMON_WORDS = frozenset(
    ("the", "a", "an", "of", "and", "fund", "funds", "etf", "etfs", "index", "trust", "portfolio")
    + ("series", "inc", "class", "share", "shares", "admiral", "investor", "institutional")
    + ("r", "tm", "s", "p", "sp")
)
MIN_SCORE = 0.6  # below this a suggestion is a wild guess
MAX_SUGGESTIONS = 3  # after this many times "No", the user is better off with a ticker
NOT_YET = "Not in FundLens yet"


@dataclass(frozen=True)
class ListedFund:
    ticker: str
    series_id: str
    name: str | None  # None: no filing in this quarter
    net_assets: Decimal


@dataclass(frozen=True)
class Match:
    """What an entry was found as: found, ask (fund is a suggestion), missing or invalid."""

    state: str
    text: str  # for the "Found as" column
    fund: ListedFund | None = None


def words(name: str) -> frozenset[str]:
    """The words that tell a fund apart: "Schwab U.S. Dividend Equity ETF" -> schwab us ..."""
    plain = re.sub(r"\((?:r|tm)\)|[.'’]", "", name.lower())  # "(R)" goes, "U.S." becomes "us"
    return frozenset(re.findall(r"[^\W_]+", plain)) - COMMON_WORDS


def _preference(fund: ListedFund) -> tuple[bool, int, str]:
    """Of one fund's share classes, name the ETF first (mutual funds: five letters ending in X)."""
    return (len(fund.ticker) == 5 and fund.ticker.endswith("X"), len(fund.ticker), fund.ticker)


class FundList:
    """The quarter's tickers and fund names, in memory."""

    def __init__(self, funds: Sequence[ListedFund]) -> None:
        self.by_ticker = {f.ticker: f for f in funds}
        per_series: dict[str, ListedFund] = {}
        for fund in sorted(funds, key=_preference):
            if fund.name:
                per_series.setdefault(fund.series_id, fund)  # keeps the first, preferred one
        self._named = [(words(f.name or ""), f) for f in per_series.values()]

    def suggestions(self, name: str) -> list[ListedFund]:
        """Funds with a similar name, best first; of equally good ones, the largest first.

        The score is the share of words in common (Dice: 1 = the same words, 0 = none).
        """
        asked = words(name)
        scored = []
        for known, fund in self._named:
            if common := len(asked & known):
                score = 2 * common / (len(asked) + len(known))
                if score >= MIN_SCORE:
                    scored.append((-score, -fund.net_assets, fund.ticker, fund))
        return [fund for *_, fund in sorted(scored)[:MAX_SUGGESTIONS]]


def load_funds(session: Session, quarter: str) -> FundList:
    sql = (ENGINE_SQL_DIR / "08_fund_names.sql").read_text(encoding="utf-8")
    return FundList(
        [
            ListedFund(ticker, series_id, name, net_assets or Decimal(0))
            for ticker, series_id, name, net_assets in session.query(sql, {"quarter": quarter})
        ]
    )


def clean(entry: str) -> str:
    """The entry without surplus spaces, and an ISIN in capitals and in one piece."""
    text = " ".join(entry.split())
    compact = text.replace(" ", "").upper()
    if is_isin(compact) or (" " not in text and ISIN_FORM.fullmatch(compact)):
        return compact
    return text


def isins_in(entries: Sequence[str], funds: FundList) -> list[str]:
    """The valid ISINs among the entries, each once: what match() needs looked up."""
    cleaned = dict.fromkeys(clean(e) for e in entries)  # a dict keeps the order, a set does not
    return [e for e in cleaned if is_isin(e) and e not in funds.by_ticker]


def match(
    entry: str,
    funds: FundList,
    securities: Mapping[str, Security | None],
    confirmed: Mapping[str, str],
    rejected: Mapping[str, Collection[str]],
) -> Match:
    """The fund behind one entry.

    securities holds the looked-up ISINs (one that is not in it could not be looked up);
    confirmed and rejected hold the user's answers, by cleaned entry.
    """
    text = clean(entry)
    if fund := funds.by_ticker.get(text.upper()):
        return _found(fund, with_ticker=False)
    if ISIN_FORM.fullmatch(text):
        return _match_isin(text, funds, securities)
    if (ticker := confirmed.get(text)) and (fund := funds.by_ticker.get(ticker)):
        return _found(fund)
    # Up to five capitals are a ticker that we do not have, not a name: no guessing.
    if re.fullmatch(r"[A-Z]{1,5}", text):
        return Match("missing", NOT_YET)
    refused = rejected.get(text, ())
    for fund in funds.suggestions(text):
        if fund.ticker not in refused:
            return Match("ask", f"Is it {fund.ticker}, {fund.name}?", fund)
    return Match("missing", NOT_YET)


def _match_isin(isin: str, funds: FundList, securities: Mapping[str, Security | None]) -> Match:
    if not is_isin(isin):
        return Match("invalid", "Not a valid ISIN: check for a typo")
    if isin not in securities:
        return Match("missing", "ISIN search is not available now: use the ticker or name")
    security = securities[isin]
    if security is None:
        return Match("missing", NOT_YET)
    if security.us_ticker and (fund := funds.by_ticker.get(security.us_ticker)):
        return _found(fund)
    return Match("missing", f"{NOT_YET}: {security.name}")


def _found(fund: ListedFund, with_ticker: bool = True) -> Match:
    if fund.name is None:
        return Match("found", f"{fund.ticker}: no holdings in this data set", fund)
    return Match("found", f"{fund.ticker}, {fund.name}" if with_ticker else fund.name, fund)


def as_csv(rows: Sequence[tuple[str, Decimal | None]]) -> str:
    """ticker,amount_usd CSV text, with quotes where a name has a comma."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(PORTFOLIO_COLUMNS)
    writer.writerows((entry, "" if amount is None else amount) for entry, amount in rows)
    return out.getvalue()


def as_ticker_csv(
    rows: Sequence[tuple[str, Decimal | None]], matches: Sequence[Match], funds: FundList
) -> str:
    """The portfolio with every fund as a ticker, ready for parse_portfolio.

    A fund that we do not have goes along under what the user typed, so the reports list it as not
    looked through and its amount still counts in the total.
    """
    out: list[tuple[str, Decimal | None]] = []
    typed: dict[str, str] = {}  # ticker -> the entry that led to it
    for (entry, amount), found in zip(rows, matches, strict=True):
        text = clean(entry)
        if not text:
            raise PortfolioError(f"The row with {amount:,.2f} USD has no fund.")
        if amount is None:
            raise PortfolioError(f"{text} has no amount.")
        if found.state == "ask":
            raise PortfolioError(f"Is {text} the fund we found? Answer Yes or No in its row first.")
        if found.state == "invalid":
            raise PortfolioError(f"{text}: {found.text[0].lower()}{found.text[1:]}.")
        # Names keep to the characters of a ticker (DECISIONS.md 23): "My fund" -> "MY-FUND".
        label = re.sub(r"[^A-Z0-9.]+", "-", text.upper()).strip("-") or "UNKNOWN"
        if label in funds.by_ticker:
            label += "-UNKNOWN"  # never let a fund that was not found pass for a listed one
        ticker = found.fund.ticker if found.fund else label
        if ticker in typed:
            raise PortfolioError(
                f"{typed[ticker]} and {text} are the same fund ({ticker}). "
                "Put the total amount in one row."
                if typed[ticker] != text
                else f"{text} is in the table more than once. Put the total amount in one row."
            )
        typed[ticker] = text
        out.append((ticker, amount))
    return as_csv(out)
