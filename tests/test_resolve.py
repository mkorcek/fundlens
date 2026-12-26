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
        ("ticker,amount_usd\nVOO,5,x\n", "line 2: expected 2 values"),
        ("ticker,amount_usd\nVOO,5\nvoo,6\n", "more than once: ['VOO']"),
    ],
)
def test_rejects_bad_files(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(PortfolioError, match=message.replace("[", r"\[").replace("]", r"\]")):
        read_portfolio(_csv(tmp_path, text))
