from decimal import Decimal
from pathlib import Path

import pytest

from fundlens.resolve import PortfolioError, Position, read_portfolio


def _csv(tmp_path: Path, text: str, encoding: str = "utf-8") -> Path:
    path = tmp_path / "portfolio.csv"
    path.write_text(text, encoding=encoding)
    return path


def test_reads_positions(tmp_path: Path) -> None:
    path = _csv(tmp_path, 'Ticker, Amount_USD\n voo ,"10,000"\nQQQ,5000.005\n\n', "utf-8-sig")
    assert read_portfolio(path) == [
        Position("VOO", Decimal("10000.00")),
        Position("QQQ", Decimal("5000.01")),  # rounded half up to cents
    ]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("symbol,amount\nVOO,1\n", "header must be"),
        ("ticker,amount_usd\n", "no positions"),
        ("ticker,amount_usd\nVOO,ten\n", "line 2: amount 'ten' is not a number"),
        ("ticker,amount_usd\nVOO,-5\n", "line 2: amount must be positive"),
        ("ticker,amount_usd\nVOO,NaN\n", "line 2: amount must be positive"),
        ("ticker,amount_usd\n,5\n", "line 2: empty ticker"),
        ("ticker,amount_usd\nVOO,1\nX' OR 1=1 --,5\n", 'line 3: ticker "X\' OR 1=1 --" may only'),
        ("ticker,amount_usd\n<b>VOO</b>,5\n", "line 2: ticker '<B>VOO</B>' may only have letters"),
        ('ticker,amount_usd\n"VO\nO",5\n', "may only have letters"),
        ("ticker,amount_usd\nVOO,5,x\n", "line 2: expected 2 values"),
        ("ticker,amount_usd\nVOO,5\nvoo,6\n", "more than once: ['VOO']"),
    ],
)
def test_rejects_bad_files(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(PortfolioError, match=message.replace("[", r"\[").replace("]", r"\]")):
        read_portfolio(_csv(tmp_path, text))


def test_tickers_may_have_digits_dots_and_hyphens() -> None:
    from fundlens.resolve import parse_portfolio

    positions = parse_portfolio("ticker,amount_usd\nbrk.b,1\nBF-A,2\nX1,3\n")
    assert [p.ticker for p in positions] == ["BRK.B", "BF-A", "X1"]


def test_portfolio_from_text_as_the_app_sends_it() -> None:
    from fundlens.resolve import parse_portfolio

    positions = parse_portfolio('\ufeffticker,amount_usd\nvoo,10000.5\n\nQQQ,"5,000"\n', "app")
    assert positions == [Position("VOO", Decimal("10000.50")), Position("QQQ", Decimal("5000.00"))]
    with pytest.raises(PortfolioError, match="app line 2"):
        parse_portfolio("ticker,amount_usd\nVOO,-1\n", "app")


def test_portfolio_typed_one_fund_per_line() -> None:
    from fundlens.resolve import parse_typed_portfolio

    typed = "ticker, amount_usd\nvoo 10000\n\nQQQ, $5,000.50\nVTI;2000\nVUG\t300\n"
    assert parse_typed_portfolio(typed) == [
        Position("VOO", Decimal("10000.00")),
        Position("QQQ", Decimal("5000.50")),
        Position("VTI", Decimal("2000.00")),
        Position("VUG", Decimal("300.00")),
    ]
    with pytest.raises(PortfolioError, match="list line 2: expected a fund and an amount"):
        parse_typed_portfolio("VOO 1\nQQQ\n", "list")
    with pytest.raises(PortfolioError, match="list line 1: amount must be positive"):
        parse_typed_portfolio("VOO 0\n", "list")
    with pytest.raises(PortfolioError, match="more than once"):
        parse_typed_portfolio("VOO 1\nvoo 2\n", "list")


def test_typed_lines_may_name_a_fund_by_isin_or_name() -> None:
    from fundlens.resolve import parse_typed_portfolio

    typed = "zz0000000008 1,000\nVanguard 500, 10,000\nVanguard 500,10000\nMy, own fund; $5\n"
    with pytest.raises(PortfolioError, match="more than once"):
        parse_typed_portfolio(typed)
    assert parse_typed_portfolio(typed.replace("500,10000", "Growth,2")) == [
        Position("ZZ0000000008", Decimal(1000)),
        Position("Vanguard 500", Decimal(10000)),
        Position("Vanguard Growth", Decimal(2)),
        Position("My, own fund", Decimal(5)),
    ]


def test_only_the_app_may_take_names() -> None:
    from fundlens.resolve import parse_portfolio

    text = 'ticker,amount_usd\n"Growth, Inc",5\nvoo,1\n'
    with pytest.raises(PortfolioError, match="may only have letters"):
        parse_portfolio(text)
    kept = parse_portfolio(text, tickers_only=False)
    assert [p.ticker for p in kept] == ["Growth, Inc", "VOO"]
    with pytest.raises(PortfolioError, match="longer than 100"):
        parse_portfolio(f"ticker,amount_usd\n{'x' * 101},5\n", tickers_only=False)
