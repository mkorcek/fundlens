"""The engine on a hand-built gold layer of two funds, with every number worked out by hand.

AAA ($1,000, as of 30 Jun): equity X 50 %, Y 30 %; cash 10 %; derivative 1 %; other 9.5 %.
BBB ($3,000, as of 31 Jan): equity X 20 %, W 60 %; cash 17 %.  -> sums to 97 %, and stale.
UNK ($500) is not in the ticker map; NOF ($500) has a series but no filing. Total $5,000.
"""

from decimal import Decimal

from fundlens.engine import NO_LEI, UNNAMED, IssuerExposure, LookThrough, public_name


def test_resolution(two_funds: LookThrough) -> None:
    assert [(p.ticker, p.status) for p in two_funds.positions] == [
        ("AAA", "ok"), ("BBB", "ok"), ("UNK", "unknown_ticker"), ("NOF", "no_filing")
    ]  # fmt: skip
    assert two_funds.total_usd == Decimal(5000)


def test_exposure_by_issuer(two_funds: LookThrough) -> None:
    got = [(x.issuer_key, x.usd, x.pct_of_portfolio, x.by_fund) for x in two_funds.issuers]
    assert got == [
        ("W", Decimal(1800), Decimal(36), {"BBB": Decimal(1800)}),
        ("X", Decimal(1100), Decimal(22), {"AAA": Decimal(500), "BBB": Decimal(600)}),
        ("Y", Decimal(300), Decimal(6), {"AAA": Decimal(300)}),
    ]


def test_buckets_add_up_to_the_portfolio(two_funds: LookThrough) -> None:
    usd = {b.bucket: b.usd for b in two_funds.buckets}
    assert usd == {
        "equity": Decimal(3200),
        "cash": Decimal(610),  # 100 + 510
        "derivative": Decimal(10),
        "other": Decimal(95),
        "net other assets": Decimal(85),  # 4,000 looked through - 3,915 in the buckets
        "not looked through": Decimal(1000),
    }
    assert sum(usd.values()) == two_funds.total_usd


def test_overlap(two_funds: LookThrough) -> None:
    (pair,) = two_funds.overlaps
    assert (pair.fund_a, pair.fund_b, pair.overlap_pct, pair.shared_count) == (
        "AAA", "BBB", Decimal(20), 1
    )  # fmt: skip
    assert [(s.issuer_key, s.weight_a, s.weight_b) for s in pair.top_shared] == [
        ("X", Decimal(50), Decimal(20))
    ]


def test_fund_summary(two_funds: LookThrough) -> None:
    a, b = two_funds.funds
    assert (a.ticker, a.holding_rows, a.percentage_sum) == ("AAA", 5, Decimal("100.5"))
    assert a.bucket_pct == {"equity": 80, "cash": 10, "derivative": 1, "other": Decimal("9.5")}
    assert a.equity_issuers == {"LEI": 2, "CUSIP6": 0, "NAME": 0}
    assert b.percentage_sum == 97


def test_findings(two_funds: LookThrough) -> None:
    assert [(f.ticker, f.severity, f.code) for f in two_funds.findings] == [
        ("UNK", "error", "unknown_ticker"),
        ("NOF", "error", "no_filing"),
        ("BBB", "warning", "stale"),  # 31 Jan is more than 120 days before 30 Jun
        ("BBB", "warning", "percentage_sum"),  # 97 % is outside 98-102 %
    ]


def test_key_conflicts_only_cover_equity(two_funds: LookThrough) -> None:
    assert two_funds.key_conflicts == []  # CUSIP6:999999 is a conflict, but held as "other"


def test_readers_see_no_cusips() -> None:
    def issuer(key: str) -> IssuerExposure:
        return IssuerExposure(key, "X", Decimal(1), Decimal(1), {}, {})

    assert issuer("CUSIP6:123ABC").public_key == NO_LEI
    assert issuer("549300S4KLFTLO7GSQ80").public_key == "549300S4KLFTLO7GSQ80"
    assert issuer("NAME:ACME CORP").public_key == "NAME:ACME CORP"
    assert issuer("NAME:123ABC101").public_key == f"NAME:{UNNAMED}"  # a CUSIP filed as the name
    assert public_name("123ABC101") == public_name("CUSIP6:123ABC") == UNNAMED
    assert public_name("3M Co") == "3M Co"
