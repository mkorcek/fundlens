"""What-if calculations on a finished look-through: limits, price changes and other amounts.

All of it is arithmetic on the numbers a run already returned, so the app can answer at once,
without another query. Like the engine it returns plain dataclasses, with no formatting.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal

from fundlens.engine import IssuerExposure, percent

CENT = Decimal("0.01")
ZERO = Decimal(0)


@dataclass(frozen=True)
class Breach:
    issuer: IssuerExposure
    over_usd: Decimal  # the amount above the limit


@dataclass(frozen=True)
class LimitCheck:
    max_pct: Decimal
    breaches: list[Breach]  # biggest exposure first
    closest_below: IssuerExposure | None  # the largest company within the limit


@dataclass(frozen=True)
class FundEffect:
    ticker: str
    held_usd: Decimal  # the company's value through this fund, before the change
    effect_usd: Decimal


@dataclass(frozen=True)
class PriceChange:
    issuer: IssuerExposure
    change_pct: Decimal
    effect_usd: Decimal
    effect_pct: Decimal  # of the whole portfolio
    total_after: Decimal
    by_fund: list[FundEffect]  # largest effect first


@dataclass(frozen=True)
class Scenario:
    total_usd: Decimal
    issuers: list[IssuerExposure]  # biggest exposure first, as in a run


@dataclass(frozen=True)
class IssuerChange:
    issuer_key: str
    issuer_name: str
    before_usd: Decimal
    after_usd: Decimal
    before_pct: Decimal
    after_pct: Decimal

    @property
    def change_usd(self) -> Decimal:
        return self.after_usd - self.before_usd


def check_limit(
    issuers: Iterable[IssuerExposure], total_usd: Decimal, max_pct: Decimal
) -> LimitCheck:
    """Companies that take more than max_pct of the portfolio; exactly max_pct is within it."""
    allowed = total_usd * max_pct / 100
    ranked = sorted(issuers, key=lambda x: x.usd, reverse=True)
    above = [x for x in ranked if x.usd > allowed]
    return LimitCheck(
        max_pct,
        [Breach(x, x.usd - allowed) for x in above],
        ranked[len(above)] if len(above) < len(ranked) else None,
    )


def price_change(issuer: IssuerExposure, total_usd: Decimal, change_pct: Decimal) -> PriceChange:
    """The effect on the portfolio when one company's shares move and everything else stays."""
    if change_pct < -100:
        raise ValueError("a share price cannot fall by more than 100 %")
    by_fund = [FundEffect(t, usd, usd * change_pct / 100) for t, usd in issuer.by_fund.items()]
    by_fund.sort(key=lambda f: (-f.held_usd, f.ticker))
    effect = issuer.usd * change_pct / 100
    return PriceChange(
        issuer, change_pct, effect, percent(effect, total_usd), total_usd + effect, by_fund
    )


def rescale(issuers: Iterable[IssuerExposure], amounts: Mapping[str, Decimal]) -> Scenario:
    """The same look-through with other amounts per fund (ticker -> USD).

    amounts lists every fund of the scenario, also one that could not be looked through: it counts
    in the total, as in a run. A fund that is missing or 0 is left out. Uses the weights, not the
    old USD amounts, so nothing is lost when a very small amount becomes a large one.
    """
    if any(amount < 0 for amount in amounts.values()):
        raise ValueError("an amount cannot be negative")
    total = sum(amounts.values(), ZERO)
    rescaled = []
    for x in issuers:
        weights = {t: w for t, w in x.weights.items() if amounts.get(t)}
        if not weights:
            continue
        by_fund = {t: amounts[t] * w / 100 for t, w in weights.items()}
        usd = sum(by_fund.values(), ZERO)
        rescaled.append(
            IssuerExposure(x.issuer_key, x.issuer_name, usd, percent(usd, total), by_fund, weights)
        )
    # The order of sql/engine/03_exposure.sql: by the amount in cents, then by key.
    rescaled.sort(key=lambda x: (-x.usd.quantize(CENT), x.issuer_key))
    return Scenario(total, rescaled)


def add_weights(
    issuers: Iterable[IssuerExposure], added: Iterable[IssuerExposure]
) -> list[IssuerExposure]:
    """The companies of both lists with the fund weights of both, as input for rescale().

    For a fund the portfolio doesn't hold yet: look it up once, then try any amount. Only the
    weights are combined; the USD amounts are those of the first list until rescale() sets them.
    """
    merged = {x.issuer_key: x for x in issuers}
    for new in added:
        old = merged.get(new.issuer_key)
        merged[new.issuer_key] = (
            replace(old, weights=old.weights | new.weights) if old else new
        )  # replace() copies with one field changed; | merges two dictionaries
    return list(merged.values())


def overlap_pct(issuers: Iterable[IssuerExposure], fund_a: str, fund_b: str) -> Decimal:
    """How alike two funds are, as in sql/engine/05_overlap.sql: the smaller weight, added up."""
    return sum(
        (
            min(x.weights[fund_a], x.weights[fund_b])
            for x in issuers
            if fund_a in x.weights and fund_b in x.weights
        ),
        ZERO,
    )


def compare(
    before: Iterable[IssuerExposure], after: Iterable[IssuerExposure]
) -> list[IssuerChange]:
    """Every company held before or after, largest exposure (on either side) first."""
    old = {x.issuer_key: x for x in before}
    new = {x.issuer_key: x for x in after}
    changes = []
    for key in old | new:
        a, b = old.get(key), new.get(key)
        changes.append(
            IssuerChange(
                key,
                (a or b).issuer_name,
                a.usd if a else ZERO,
                b.usd if b else ZERO,
                a.pct_of_portfolio if a else ZERO,
                b.pct_of_portfolio if b else ZERO,
            )
        )
    return sorted(changes, key=lambda c: (-max(c.before_usd, c.after_usd), c.issuer_key))
