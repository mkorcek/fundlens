"""The app's what-if views, run without a browser (skipped when streamlit is not installed)."""

from decimal import Decimal

import pytest

from fundlens.engine import IssuerExposure, LookThrough

pytest.importorskip("streamlit")
import pandas as pd  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from fundlens.app_views import company_labels, scenario_amounts  # noqa: E402


def price_page() -> None:  # AppTest runs this function's source as a script of its own
    import streamlit as st

    from fundlens.app_views import price_view

    price_view(st.session_state.result)


def limits_page() -> None:
    import streamlit as st

    from fundlens.app_views import limits_view

    limits_view(st.session_state.result)


def scenario_page() -> None:
    from decimal import Decimal

    import streamlit as st

    from fundlens.app_views import scenario_results
    from fundlens.engine import IssuerExposure
    from fundlens.resolve import FundFiling, ResolvedPosition

    def lookup(ticker: str):  # CCC: 10 % X, 90 % Z; any other ticker is unknown
        one = Decimal(1)
        if ticker != "CCC":
            return ResolvedPosition(ticker, one, None, None), []
        filing = FundFiling("S4", "Fund C", "acc-4", "4", "NPORT-P", None, one)
        weights = {"X": Decimal(10), "Z": Decimal(90)}
        held = [IssuerExposure(k, k, w, w, {"CCC": w}, {"CCC": w}) for k, w in weights.items()]
        return ResolvedPosition(ticker, one, "S4", filing), held

    scenario_results(st.session_state.result, st.session_state.amounts, lookup)


def scenario_view_page() -> None:
    import streamlit as st

    from fundlens.app_views import scenario_view

    scenario_view(st.session_state.result, "run-1", None)


def open_page(page, result: LookThrough, **state) -> AppTest:
    app = AppTest.from_function(page)
    for name, value in {"result": result, **state}.items():
        app.session_state[name] = value
    app.run()
    assert not app.exception
    return app


def metrics(app: AppTest) -> dict[str, str]:
    return {m.label: m.value for m in app.metric}


def test_price_view_starts_with_the_largest_company(two_funds: LookThrough) -> None:
    app = open_page(price_page, two_funds)
    assert app.selectbox[0].value == "W"  # $1,800 through BBB
    assert metrics(app) == {
        "Effect on your portfolio": "-360.00 USD",
        "Portfolio after": "4,640.00 USD",
    }
    assert app.metric[0].delta == "-7.20%"


def test_price_view_follows_its_inputs(two_funds: LookThrough) -> None:
    app = open_page(price_page, two_funds)
    app.selectbox[0].set_value("X")
    app.slider[0].set_value(10).run()
    assert not app.exception
    assert metrics(app)["Effect on your portfolio"] == "+110.00 USD"
    app.slider[0].set_value(0).run()
    assert not app.exception
    assert metrics(app)["Effect on your portfolio"] == "0.00 USD"


def test_limits_view(two_funds: LookThrough) -> None:
    app = open_page(limits_page, two_funds)
    assert "Type a limit" in app.info[0].value  # nothing is judged before a limit is set
    app.number_input[0].set_value(20.0).run()
    assert not app.exception
    assert app.markdown[0].value == "#### 2 companies are above your 20% limit"
    assert app.caption[0].value == "Closest below the limit: Y & Sons <Ltd>, 6.00%."
    app.number_input[0].set_value(36.0).run()  # W is exactly 36 %
    assert app.markdown[0].value == "#### No company is above your 36% limit"
    app.number_input[0].set_value(22.5).run()
    assert app.markdown[0].value == "#### 1 company is above your 22.5% limit"


def amounts(**usd: int) -> dict[str, Decimal]:
    return {ticker: Decimal(value) for ticker, value in usd.items()}


def test_scenario_starts_with_the_portfolio_unchanged(two_funds: LookThrough) -> None:
    app = open_page(scenario_view_page, two_funds)
    assert "Change an amount" in app.info[0].value
    version = app.session_state["scenario_version"]
    app.run()
    assert app.session_state["scenario_version"] == version  # a new table would drop the edit
    assert not app.exception and "Change an amount" in app.info[0].value


def test_scenario_other_amounts_and_limit(two_funds: LookThrough) -> None:
    new = amounts(AAA=3000, BBB=1000, UNK=500, NOF=0)
    app = open_page(scenario_page, two_funds, amounts=new, limit_company=20.0)
    assert metrics(app) == {
        "Scenario total": "4,500 USD",
        "Companies": "3",
        "Above your 20% limit": "1",
    }
    assert [m.delta for m in app.metric] == ["-500.00 USD", "no change", "-1"]
    assert "Not looked through: UNK" in app.warning[0].value


def test_scenario_with_a_new_and_an_unknown_fund(two_funds: LookThrough) -> None:
    new = amounts(AAA=1000, CCC=1000, NEW=1000)
    app = open_page(scenario_page, two_funds, amounts=new)
    assert metrics(app)["Companies"] == "3"  # X, Y and the new fund's Z; W went with BBB
    assert metrics(app)["Above your limit"] == "Not set"
    assert "Not looked through: NEW" in app.warning[0].value
    assert app.markdown[-1].value == "**Overlap of the new funds**"


def test_scenario_with_nothing_left(two_funds: LookThrough) -> None:
    app = open_page(scenario_page, two_funds, amounts=amounts(AAA=0))
    assert "Every amount is 0" in app.info[0].value


def test_scenario_amounts_from_the_table() -> None:
    def table(*rows: tuple) -> pd.DataFrame:
        return pd.DataFrame(rows, columns=["ticker", "now", "scenario"])

    rows = table(("AAA", 1.0, 10.5), (" vti ", None, 20.0), ("BBB", 5.0, None), (None, None, None))
    assert scenario_amounts(rows) == {"AAA": Decimal("10.50"), "VTI": 20, "BBB": 0}
    with pytest.raises(ValueError, match="AAA is in the table more than once"):
        scenario_amounts(table(("AAA", 1.0, 1.0), ("aaa", None, 2.0)))
    with pytest.raises(ValueError, match="needs a ticker"):
        scenario_amounts(table((None, None, 2.0)))
    with pytest.raises(ValueError, match="may only have letters, digits, dots and hyphens"):
        scenario_amounts(table(("X' OR 1=1 --", None, 2.0)))


def test_company_labels_tell_same_names_apart_without_cusips() -> None:
    issuers = [
        IssuerExposure(key, name, Decimal(1), Decimal(1), {}, {})
        for key, name in [("L1", "Solo"), ("CUSIP6:123ABC", "Twin"), ("CUSIP6:456DEF", "Twin")]
    ]
    assert company_labels(issuers) == {
        "L1": "Solo",
        "CUSIP6:123ABC": "Twin (no LEI (CUSIP match))",
        "CUSIP6:456DEF": "Twin (no LEI (CUSIP match)) #2",
    }


def test_scenario_limit_on_the_number_of_funds() -> None:
    rows = pd.DataFrame({"ticker": ["AAA", "BBB", "CCC"], "now": 0.0, "scenario": [1.0, 2.0, 0.0]})
    assert len(scenario_amounts(rows, max_funds=2)) == 3  # a fund at 0 does not count
    with pytest.raises(ValueError, match="at most 1 funds"):
        scenario_amounts(rows, max_funds=1)
