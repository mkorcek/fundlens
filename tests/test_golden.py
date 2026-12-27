"""Golden values from PLAN.md, checked against the real 2026q3 gold layer.

These need the full data set, so they are skipped unless data/nport.duckdb holds a built 2026q3
(run `fundlens ingest` and `fundlens model` first). The first test checks the gold tables, the
others the engine with the demo portfolio.

Each test runs for dev (DuckDB) and, when FUNDLENS_TEST_PROD=1 is set, also for prod (the
Databricks workspace in fundlens.local.yaml), so both engines must give the same numbers.
"""

import os
from decimal import Decimal

import pytest

from fundlens.backend import Session, backend_for
from fundlens.cli import parse_config
from fundlens.config import PROJECT_ROOT, Config
from fundlens.engine import LookThrough, look_through, look_up_fund
from fundlens.resolve import Position, read_portfolio
from fundlens.whatif import add_weights, overlap_pct, rescale

QUARTER = "2026q3"
NVDA = "549300S4KLFTLO7GSQ80"
PROD = pytest.mark.skipif(
    not os.environ.get("FUNDLENS_TEST_PROD"), reason="set FUNDLENS_TEST_PROD=1 to check Databricks"
)
ENVS = ["dev", pytest.param("prod", marks=PROD)]

# ticker: (series, accession, holding rows, sum of PERCENTAGE, NVIDIA weight, equity issuers)
GOLDEN = {
    "VOO": ("S000002839", "0000036405-26-000473", 520, "100.09", "7.5142", 503),
    "QQQ": ("S000101292", "0001067839-26-000030", 105, "100.28", "7.5968", 101),
    "VUG": ("S000002842", "0000036405-26-000474", 152, "100.27", "12.6294", 145),
    "VTI": ("S000002848", "0000036405-26-000480", 3546, "100.47", "6.3554", 3479),
}


def _built(session: Session) -> bool:
    try:
        rows = session.query(
            "select count(*) from gold.fund_issuer_weight where dataset_quarter = $quarter",
            {"quarter": QUARTER},
        )
    except Exception:  # no such table: the gold layer was never built
        return False
    return bool(rows[0][0])


@pytest.fixture(scope="module", params=ENVS)
def con(request: pytest.FixtureRequest):
    """An open session on the env's gold layer; skips when it is not built."""
    if request.param == "dev" and not Config().database_path.exists():
        pytest.skip("no data/nport.duckdb")
    config = parse_config(["--env", request.param])
    # yield hands the session to the tests; the with block closes it after the last one
    with backend_for(config).session(read_only=True) as session:
        if not _built(session):
            pytest.skip(f"{request.param}: gold layer not built for {QUARTER}")
        yield session


@pytest.mark.parametrize("ticker", GOLDEN)
def test_golden_fund(con: Session, ticker: str) -> None:
    series, accession, rows, pct_sum, nvda, issuers = GOLDEN[ticker]
    (found,) = con.query(
        "select f.series_id, f.accession_number from ref.fund_tickers t "
        "join gold.latest_filing f on f.series_id = t.series_id and f.dataset_quarter = $quarter "
        "where t.ticker = $ticker and t.dataset_quarter = $quarter",
        {"quarter": QUARTER, "ticker": ticker},
    )
    assert found == (series, accession)
    ((total_rows, total_pct, nvda_pct, equity_issuers),) = con.query(
        "select sum(holding_rows), sum(weight_pct), "
        "sum(case when issuer_key = $nvda and asset_bucket = 'equity' then weight_pct end), "
        "count(distinct case when asset_bucket = 'equity' then issuer_key end) "
        "from gold.fund_issuer_weight where dataset_quarter = $quarter and series_id = $series",
        {"nvda": NVDA, "quarter": QUARTER, "series": series},
    )
    assert total_rows == rows
    assert round(total_pct, 2) == Decimal(pct_sum)
    assert abs(nvda_pct - Decimal(nvda)) < Decimal("0.0001")
    assert equity_issuers == issuers


# PLAN.md values (prototype). Overlap % must match within 0.1 point. The shared-company counts
# differ for two pairs, explained in DECISIONS.md #11: Baker Hughes stays split under the 90 %
# crosswalk rule (both pairs -1), and QQQ-VTI's 92 could not be reproduced under any rule set.
TOP5 = [
    ("NVIDIA", "1637.25"),
    ("APPLE", "1459.89"),
    ("ALPHABET", "1310.51"),
    ("MICROSOFT", "952.03"),
    ("AMAZON", "760.79"),
]
NVDA_BY_FUND = {"VOO": "751.42", "QQQ": "379.84", "VUG": "378.88", "VTI": "127.11"}
OVERLAP = {  # pair: (PLAN %, PLAN shared, our shared)
    ("VOO", "VTI"): ("88.1", 501, 501),
    ("QQQ", "VUG"): ("59.2", 55, 55),
    ("VOO", "VUG"): ("57.5", 121, 121),
    ("QQQ", "VOO"): ("54.5", 87, 86),
    ("VTI", "VUG"): ("52.2", 145, 145),
    ("QQQ", "VTI"): ("48.2", 92, 90),
}
CENT = Decimal("0.01")


@pytest.fixture(scope="module")
def demo(con: Session) -> LookThrough:
    portfolio = read_portfolio(PROJECT_ROOT / "portfolios" / "demo.csv")
    return look_through(con, portfolio, QUARTER)


def test_golden_exposure(demo: LookThrough) -> None:
    assert demo.total_usd == Decimal(20000)
    assert len(demo.issuers) >= len(TOP5)
    for issuer, (name, usd) in zip(demo.issuers, TOP5, strict=False):  # first 5 issuers only
        assert issuer.issuer_name.upper().startswith(name), issuer.issuer_name
        assert issuer.usd.quantize(CENT) == Decimal(usd), name
    nvda = demo.issuers[0]
    assert nvda.issuer_key == NVDA
    assert nvda.pct_of_portfolio.quantize(CENT) == Decimal("8.19")
    assert {t: v.quantize(CENT) for t, v in nvda.by_fund.items()} == {
        t: Decimal(v) for t, v in NVDA_BY_FUND.items()
    }
    assert not demo.findings


def test_golden_overlap(demo: LookThrough) -> None:
    got = {(o.fund_a, o.fund_b): o for o in demo.overlaps}
    assert set(got) == set(OVERLAP)
    for pair, (pct, _, shared) in OVERLAP.items():
        assert abs(got[pair].overlap_pct - Decimal(pct)) <= Decimal("0.1"), pair
        assert got[pair].shared_count == shared, pair


def test_golden_scenario_equals_a_full_run(con: Session, demo: LookThrough) -> None:
    """$2,000 from QQQ to VTI and VUG sold: recalculated, and as a run of its own."""
    amounts = {"VOO": 10000, "QQQ": 3000, "VUG": 0, "VTI": 4000}
    amounts = {t: Decimal(a) for t, a in amounts.items()}
    scenario = rescale(demo.issuers, amounts)
    run = look_through(con, [Position(t, a) for t, a in amounts.items() if a], QUARTER)
    assert scenario.total_usd == run.total_usd
    assert len(scenario.issuers) == len(run.issuers)
    for got, want in zip(scenario.issuers, run.issuers, strict=True):
        assert got.issuer_key == want.issuer_key
        assert abs(got.usd - want.usd) < Decimal("0.0001"), got.issuer_name
        assert got.by_fund.keys() == want.by_fund.keys()


def test_golden_overlap_recalculated(demo: LookThrough) -> None:
    for o in demo.overlaps:
        assert overlap_pct(demo.issuers, o.fund_a, o.fund_b) == o.overlap_pct


def test_golden_new_fund_equals_a_full_run(con: Session, demo: LookThrough) -> None:
    """VOO and QQQ from one run, VUG looked up on its own: the same as a run with all three."""
    amounts = {"VOO": Decimal(10000), "QQQ": Decimal(5000), "VUG": Decimal(3000)}
    first = look_through(con, [Position(t, amounts[t]) for t in ("VOO", "QQQ")], QUARTER)
    position, held = look_up_fund(con, "VUG", QUARTER)
    assert position.status == "ok"
    scenario = rescale(add_weights(first.issuers, held), amounts)
    run = look_through(con, [Position(t, a) for t, a in amounts.items()], QUARTER)
    assert [x.issuer_key for x in scenario.issuers] == [x.issuer_key for x in run.issuers]
    for got, want in zip(scenario.issuers, run.issuers, strict=True):
        assert abs(got.usd - want.usd) < Decimal("0.0001"), got.issuer_name
    assert look_up_fund(con, "NOSUCH", QUARTER)[0].status == "unknown_ticker"
