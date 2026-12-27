"""The app's what-if views, run without a browser (skipped when streamlit is not installed)."""

import pytest

from fundlens.engine import LookThrough

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402


def price_page() -> None:  # AppTest runs this function's source as a script of its own
    import streamlit as st

    from fundlens.app_views import price_view

    price_view(st.session_state.result)


def limits_page() -> None:
    import streamlit as st

    from fundlens.app_views import limits_view

    limits_view(st.session_state.result)


def open_page(page, result: LookThrough) -> AppTest:
    app = AppTest.from_function(page)
    app.session_state["result"] = result
    app.run()
    assert not app.exception
    return app


def metrics(app: AppTest) -> dict[str, str]:
    return {m.label: m.value for m in app.metric}


def test_price_view_starts_with_the_largest_company(two_funds: LookThrough) -> None:
    app = open_page(price_page, two_funds)
    assert app.selectbox[0].value == "W"  # $1,800 through BBB
    assert metrics(app) == {
        "Effect on your portfolio": "-$360.00 (-7.20%)",
        "Portfolio after": "$4,640.00",
    }


def test_price_view_follows_its_inputs(two_funds: LookThrough) -> None:
    app = open_page(price_page, two_funds)
    app.selectbox[0].set_value("X")
    app.slider[0].set_value(10).run()
    assert not app.exception
    assert metrics(app)["Effect on your portfolio"] == "+$110.00 (+2.20%)"
    app.slider[0].set_value(0).run()
    assert not app.exception
    assert metrics(app)["Effect on your portfolio"] == "$0.00 (0.00%)"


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
