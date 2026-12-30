"""What a typed ticker, ISIN or fund name is recognised as. The ISINs are made up."""

from decimal import Decimal

import duckdb
import pytest

from fundlens.backend import DuckDBSession
from fundlens.fund_input import FundList, ListedFund, as_ticker_csv, isins_in, load_funds, match
from fundlens.openfigi import Security
from fundlens.resolve import PortfolioError, parse_portfolio

US_ISIN, OTHER_ISIN = "US0000000002", "ZZ0000000008"


def fund(ticker: str, series: str, name: str | None, size: int = 1) -> ListedFund:
    return ListedFund(ticker, series, name, Decimal(size))


FUNDS = FundList(
    [
        fund("VFIAX", "S1", "VANGUARD 500 INDEX FUND", 1600),
        fund("VOO", "S1", "VANGUARD 500 INDEX FUND", 1600),
        fund("VOOG", "S2", "VANGUARD S&P 500 GROWTH INDEX FUND", 27),
        fund("VTI", "S3", "VANGUARD TOTAL STOCK MARKET INDEX FUND", 2200),
        fund("SCHD", "S4", "Schwab U.S. Dividend Equity ETF", 95),
        fund("CORE", "S5", "Some Other Fund"),
        fund("OLD", "S6", None),
    ]
)


def found(entry: str, securities=None, confirmed=None, rejected=None) -> tuple[str, str]:
    m = match(entry, FUNDS, securities or {}, confirmed or {}, rejected or {})
    return m.state, m.text


def test_a_ticker_always_wins() -> None:
    assert found(" voo ") == ("found", "VANGUARD 500 INDEX FUND")
    assert found("core") == ("found", "Some Other Fund")  # never "Is it ... Core ...?"
    assert found("OLD") == ("found", "OLD: no holdings in this data set")
    assert found("SPY") == ("missing", "Not in FundLens yet")  # an unknown ticker: no guessing


@pytest.mark.parametrize(
    ("typed", "ticker"),
    [
        ("Vanguard 500", "VOO"),  # the ETF, not one of its mutual fund classes
        ("vanguard s&p 500 ETF", "VOO"),  # not the growth fund, though that has "S&P" in its name
        ("Vanguard S&P 500 Growth", "VOOG"),
        ("Vanguard Total Stock Market ETF", "VTI"),
        ("Schwab US Dividend", "SCHD"),
    ],
)
def test_a_name_is_a_question(typed: str, ticker: str) -> None:
    m = match(typed, FUNDS, {}, {}, {})
    assert m.state == "ask" and m.fund.ticker == ticker
    assert m.text == f"Is it {ticker}, {m.fund.name}?"


def test_yes_and_no() -> None:
    assert found("Vanguard 500", confirmed={"Vanguard 500": "VOO"}) == (
        "found",
        "VOO, VANGUARD 500 INDEX FUND",
    )
    after_no = match("Vanguard 500", FUNDS, {}, {}, {"Vanguard 500": {"VOO"}})
    assert after_no.state == "ask" and after_no.fund.ticker == "VOOG"  # the next best
    refused = {"Vanguard 500": {"VOO", "VOOG"}}
    assert found("Vanguard 500", rejected=refused) == ("missing", "Not in FundLens yet")


def test_names_without_a_good_match() -> None:
    for name in ("Swedbank Robur Access Edge USA", "index fund", "???"):
        assert found(name) == ("missing", "Not in FundLens yet")


def test_isins() -> None:
    known = {US_ISIN: Security("VANGUARD 500 ETF", "VOO"), OTHER_ISIN: Security("EDGE-C", None)}
    assert isins_in(["voo", US_ISIN, "us 0000000002", "US0000000003"], FUNDS) == [US_ISIN]
    assert found(US_ISIN.lower(), known) == ("found", "VOO, VANGUARD 500 INDEX FUND")
    assert found(OTHER_ISIN, known) == ("missing", "Not in FundLens yet: EDGE-C")
    assert found(OTHER_ISIN, {OTHER_ISIN: None}) == ("missing", "Not in FundLens yet")
    assert "not available now" in found(OTHER_ISIN)[1]
    assert found("US0000000003")[1] == "Not a valid ISIN: check for a typo"


def ticker_csv(*rows: tuple[str, int | None], confirmed=None) -> str:
    typed = [(entry, None if usd is None else Decimal(usd)) for entry, usd in rows]
    matches = [match(entry, FUNDS, {}, confirmed or {}, {}) for entry, _ in typed]
    return as_ticker_csv(typed, matches, FUNDS)


def test_the_portfolio_ends_as_tickers() -> None:
    yes = {"Vanguard 500": "VOO"}
    text = ticker_csv(("Vanguard 500", 10), (OTHER_ISIN, 5), ("My fund's <b>", 3), confirmed=yes)
    assert [p.ticker for p in parse_portfolio(text)] == ["VOO", OTHER_ISIN, "MY-FUND-S-B"]
    # Not recognised, so it must not turn into the listed fund by losing its quote.
    assert "VOO-UNKNOWN,1" in ticker_csv(("VOO'", 1))


def test_the_portfolio_is_not_run_with_open_questions() -> None:
    with pytest.raises(PortfolioError, match="Answer Yes or No"):
        ticker_csv(("Vanguard 500", 10))
    with pytest.raises(PortfolioError, match="VOO has no amount"):
        ticker_csv(("VOO", None))
    with pytest.raises(PortfolioError, match="10.00 USD has no fund"):
        ticker_csv(("", 10))
    with pytest.raises(PortfolioError, match="VOO and Vanguard 500 are the same fund"):
        ticker_csv(("VOO", 1), ("Vanguard 500", 10), confirmed={"Vanguard 500": "VOO"})
    with pytest.raises(PortfolioError, match="VOO is in the table more than once"):
        ticker_csv(("VOO", 1), ("VOO", 2))
    with pytest.raises(PortfolioError, match="US0000000003: not a valid ISIN"):
        ticker_csv(("US0000000003", 1))


def test_load_funds_reads_one_quarter() -> None:
    with duckdb.connect() as con:
        con.execute(
            "create schema ref; create schema gold;"
            "create table ref.fund_tickers as select * from (values ('AAA', 'S1', '2026q3'), "
            "('NOF', 'S2', '2026q3'), ('NEW', 'S1', '2026q4'), (null, 'S1', '2026q3')) "
            "t(ticker, series_id, dataset_quarter);"
            "create table gold.latest_filing as select * from (values "
            "('S1', 'Fund A', 5.5, '2026q3'), ('S1', 'Fund A new', 6.5, '2026q4')) "
            "t(series_id, series_name, net_assets, dataset_quarter)"
        )
        funds = load_funds(DuckDBSession(con), "2026q3")
    assert funds.by_ticker == {
        "AAA": ListedFund("AAA", "S1", "Fund A", Decimal("5.5")),
        "NOF": ListedFund("NOF", "S2", None, Decimal(0)),
    }
