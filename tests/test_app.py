"""The whole page of the app, run without a browser (skipped when streamlit is not installed)."""

from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from fundlens import backend, column_lineage  # noqa: E402

APP = Path(__file__).parents[1] / "streamlit_app.py"


def test_a_portfolio_with_a_name_and_an_unknown_fund(
    two_funds_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_lineage(config, output: Path, session) -> Path:  # needs bronze and silver tables
        output.write_text("lineage")
        return output

    monkeypatch.setenv("FUNDLENS_ENV", "dev")
    monkeypatch.setattr(backend, "backend_for", lambda c: backend.DuckDBBackend(two_funds_db))
    monkeypatch.setattr(column_lineage, "write_column_lineage", no_lineage)
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not app.exception

    assert len(app.session_state["portfolio"]) == 5  # the demo's four funds and an empty row

    next(b for b in app.button if b.label == "Help and other options").click().run()
    app.text_area[0].set_value("aaa 1000\nFund B, 3,000\nMy own fund, 1000")
    next(b for b in app.button if b.label == "Use this list").click().run()
    run = next(b for b in app.button if b.label == "Run")
    run.click().run()
    assert not app.exception
    assert "Is Fund B the fund we found?" in app.error[0].value

    app.session_state["confirmed"] = {"Fund B": "BBB"}  # what a click on Yes stores
    next(b for b in app.button if b.label == "Run").click().run()
    assert not app.exception and not app.error
    values = {m.label: m.value for m in app.metric}
    assert values["Portfolio"] == "5,000.00 USD"
    assert values["Funds looked through"] == "2 of 3"
    assert "MY-OWN-FUND (not in FundLens yet)" in app.warning[0].value
