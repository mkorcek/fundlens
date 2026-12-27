"""What-if calculations on the two hand-built funds of conftest.py, worked out by hand.

AAA $1,000: X 50 %, Y 30 %. BBB $3,000: X 20 %, W 60 %. Two more funds of $500 each are not looked
through. Total $5,000, so W = $1,800 (36 %), X = $1,100 (22 %), Y = $300 (6 %).
"""

from decimal import Decimal

import pytest

from fundlens.engine import IssuerExposure, LookThrough
from fundlens.whatif import add_weights, check_limit, compare, price_change, rescale

NOT_LOOKED_THROUGH = {"UNK": Decimal(500), "NOF": Decimal(500)}


def test_limit_lists_companies_above_it(two_funds: LookThrough) -> None:
    check = check_limit(two_funds.issuers, two_funds.total_usd, Decimal(20))
    assert [(b.issuer.issuer_key, b.over_usd) for b in check.breaches] == [("W", 800), ("X", 100)]
    assert check.closest_below and check.closest_below.issuer_key == "Y"


def test_exactly_at_the_limit_is_within_it(two_funds: LookThrough) -> None:
    check = check_limit(two_funds.issuers, two_funds.total_usd, Decimal(22))  # X is exactly 22 %
    assert [b.issuer.issuer_key for b in check.breaches] == ["W"]
    assert check.closest_below and check.closest_below.issuer_key == "X"


def test_limit_below_every_company_and_empty_portfolio(two_funds: LookThrough) -> None:
    check = check_limit(two_funds.issuers, two_funds.total_usd, Decimal(1))
    assert len(check.breaches) == 3 and check.closest_below is None
    empty = check_limit([], Decimal(0), Decimal(5))
    assert empty.breaches == [] and empty.closest_below is None


def test_price_fall_by_fund(two_funds: LookThrough) -> None:
    x = two_funds.issuers[1]
    change = price_change(x, two_funds.total_usd, Decimal(-30))
    assert (change.effect_usd, change.effect_pct, change.total_after) == (
        -330,
        Decimal("-6.6"),
        4670,
    )
    assert [(f.ticker, f.held_usd, f.effect_usd) for f in change.by_fund] == [
        ("BBB", 600, -180),
        ("AAA", 500, -150),
    ]


def test_price_rise_and_impossible_fall(two_funds: LookThrough) -> None:
    x = two_funds.issuers[1]
    assert price_change(x, two_funds.total_usd, Decimal(10)).effect_usd == 110
    with pytest.raises(ValueError, match="more than 100"):
        price_change(x, two_funds.total_usd, Decimal(-101))


def test_same_amounts_give_the_same_look_through(two_funds: LookThrough) -> None:
    amounts = {p.ticker: p.amount_usd for p in two_funds.positions}
    scenario = rescale(two_funds.issuers, amounts)
    assert scenario.total_usd == two_funds.total_usd
    assert scenario.issuers == two_funds.issuers


def test_other_amounts(two_funds: LookThrough) -> None:
    amounts = {"AAA": Decimal(3000), "BBB": Decimal(1000), **NOT_LOOKED_THROUGH}
    after = rescale(two_funds.issuers, amounts)
    assert after.total_usd == 5000
    assert [(x.issuer_key, x.usd, x.pct_of_portfolio) for x in after.issuers] == [
        ("X", 1700, 34),  # 1,500 + 200
        ("Y", 900, 18),
        ("W", 600, 12),
    ]
    changes = compare(two_funds.issuers, after.issuers)
    assert [(c.issuer_key, c.change_usd) for c in changes] == [("W", -1200), ("X", 600), ("Y", 600)]


def test_fund_set_to_zero_drops_its_companies(two_funds: LookThrough) -> None:
    after = rescale(two_funds.issuers, {"AAA": Decimal(1000), "BBB": Decimal(0)})
    assert after.total_usd == 1000
    assert [(x.issuer_key, x.pct_of_portfolio) for x in after.issuers] == [("X", 50), ("Y", 30)]
    gone = {c.issuer_key: c for c in compare(two_funds.issuers, after.issuers)}["W"]
    assert (gone.before_usd, gone.after_usd, gone.after_pct) == (1800, 0, 0)
    with pytest.raises(ValueError, match="negative"):
        rescale(two_funds.issuers, {"AAA": Decimal(-1)})


def test_everything_set_to_zero(two_funds: LookThrough) -> None:
    after = rescale(two_funds.issuers, {"AAA": Decimal(0), "BBB": Decimal(0)})
    assert (after.total_usd, after.issuers) == (0, [])


def test_a_new_fund_adds_its_weights(two_funds: LookThrough) -> None:
    def held(key: str, weight: int) -> IssuerExposure:
        return IssuerExposure(
            key,
            f"{key} Corp",
            Decimal(1),
            Decimal(1),
            {"CCC": Decimal(1)},
            {"CCC": Decimal(weight)},
        )

    combined = add_weights(two_funds.issuers, [held("X", 10), held("Z", 90)])
    after = rescale(combined, {"AAA": Decimal(1000), "CCC": Decimal(1000)})
    assert {x.issuer_key: x.by_fund for x in after.issuers} == {
        "X": {"AAA": 500, "CCC": 100},
        "Y": {"AAA": 300},
        "Z": {"CCC": 900},
    }
