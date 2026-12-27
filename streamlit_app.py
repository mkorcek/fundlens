"""FundLens web app: enter a portfolio, look through it, read and download the reports.

Run locally (dev, DuckDB):   .venv/bin/streamlit run streamlit_app.py
Run against Databricks:      FUNDLENS_ENV=prod .venv/bin/streamlit run streamlit_app.py
As a Databricks App, app.yaml sets FUNDLENS_ENV=prod and the SQL warehouse; sign-in is the app's
own service principal.

Streamlit re-runs this whole script from the top on every click, like a page reload; values that
must survive a click live in st.session_state (a per-browser-tab dictionary).
"""

from __future__ import annotations

import dataclasses
import io
import json
import sys
import tempfile
import zipfile
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))  # the app runs from the repository files, not a wheel

import pandas as pd  # noqa: E402  (imports after the path change above)
import streamlit as st  # noqa: E402
import streamlit.components.v1 as components  # noqa: E402

st.set_page_config(page_title="FundLens", page_icon="🔍", layout="wide")

from fundlens.backend import backend_for  # noqa: E402
from fundlens.cli import parse_config  # noqa: E402
from fundlens.column_lineage import write_column_lineage  # noqa: E402
from fundlens.engine import look_through  # noqa: E402
from fundlens.report import write_reports  # noqa: E402
from fundlens.resolve import PortfolioError, parse_portfolio, parse_typed_portfolio  # noqa: E402

DEMO = ROOT / "portfolios" / "demo.csv"
TABS = [  # (tab title, report file)
    ("Overview", "index.html"),
    ("Exposure", "exposure.html"),
    ("Overlap", "overlap.html"),
    ("Data quality", "data_quality.html"),
]
REPORT_FILES = [name for _, name in TABS]
LINEAGE = "lineage_columns.html"  # linked from the reports' footer, not a tab
STATUS = {"ok": "looked through", "unknown_ticker": "ticker not found", "no_filing": "no filing"}

config = parse_config([])  # environment from FUNDLENS_ENV, as for the command line
backend = backend_for(config)


@st.cache_data(ttl=600, show_spinner=False)
def built_quarters() -> list[str]:
    """Quarters with a built gold layer, newest first (cached for 10 minutes)."""
    with backend.session() as session:
        rows = session.query("select distinct dataset_quarter from gold.latest_filing")
    return sorted((r[0] for r in rows), reverse=True)


def frame(text: str, name: str) -> pd.DataFrame:
    return frame_from(parse_portfolio(text, name))


def frame_from(positions: list) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": [p.ticker for p in positions],
            "amount_usd": [float(p.amount_usd) for p in positions],
        }
    )


def set_portfolio(df: pd.DataFrame) -> None:
    st.session_state.portfolio = df
    st.session_state.editor_version = st.session_state.get("editor_version", 0) + 1


def as_csv(df: pd.DataFrame) -> str:
    rows = df.dropna(how="all")
    lines = ["ticker,amount_usd"]
    for ticker, amount in zip(rows["ticker"], rows["amount_usd"], strict=True):
        ticker = "" if pd.isna(ticker) else str(ticker)
        amount = "" if pd.isna(amount) else str(Decimal(str(amount)))
        lines.append(f"{ticker},{amount}")
    return "\n".join(lines) + "\n"


@st.cache_data(ttl=3600, show_spinner=False)
def lineage_page(quarter: str) -> str:
    """The column lineage page for a quarter; the same for every portfolio, so built once."""
    with tempfile.TemporaryDirectory() as folder, backend.session(read_only=True) as session:
        run_config = dataclasses.replace(config, quarter=quarter)  # a copy with one field changed
        path = write_column_lineage(run_config, Path(folder) / LINEAGE, session)
        return path.read_text(encoding="utf-8")


def run(text: str, quarter: str) -> dict:
    positions = parse_portfolio(text, "your portfolio")
    with backend.session(read_only=True) as session:
        result = look_through(session, positions, quarter)
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder)
        (out / LINEAGE).write_text(lineage_page(quarter), encoding="utf-8")
        write_reports(result, out, out / LINEAGE)
        pages = {
            name: (out / name).read_text(encoding="utf-8") for name in [*REPORT_FILES, LINEAGE]
        }
    return {"quarter": quarter, "result": result, "pages": pages, "csv": text}


# The reports link to each other by file name (exposure.html, ...). Inside the app they live in one
# frame with no files behind it, so a small script swaps in the linked page instead.
NAVIGATE = """<script>
window.__fundlensNav = window.__fundlensNav || function () {
  document.addEventListener("click", function (event) {
    var link = event.target.closest("a");
    var target = link && (link.getAttribute("href") || "").split("#");
    if (!target || !window.__fundlensPages[target[0]] || link.target === "_blank") return;
    event.preventDefault();
    document.open();
    document.write(window.__fundlensPages[target[0]]);
    document.close();
    if (target[1]) setTimeout(function () { location.hash = target[1]; }, 0);
    else window.scrollTo(0, 0);
  });
};
window.__fundlensNav();
// Links that open a new tab (the lineage page) get a real address: the page itself as a blob,
// so a click, a middle click and "Open in new tab" all work. It needs no other page.
document.querySelectorAll('a[target="_blank"]').forEach(function (link) {
  var page = window.__fundlensPages[link.getAttribute("href")];
  if (page) {
    link.href = URL.createObjectURL(new Blob([page], { type: "text/html" }));
  }
});
</script>"""


def viewer(pages: dict[str, str]) -> str:
    """The overview page, with every report page carried along for in-frame navigation."""
    with_nav = {  # the lineage page opens in a tab of its own, so it does without the script
        name: html if name == LINEAGE else html.replace("</body>", NAVIGATE + "</body>")
        for name, html in pages.items()
    }
    data = json.dumps(with_nav).replace("</", "<\\/")  # keep "</script>" inside the JSON harmless
    bootstrap = f"<script>window.__fundlensPages = {data};</script>"
    return with_nav["index.html"].replace("<head>", "<head>" + bootstrap, 1)


def as_of_label(dates: list) -> str:
    """One date, or a short range that fits the metric: "May - Jun 2026"."""
    if not dates:
        return "-"
    first, last = dates[0], dates[-1]
    if first == last:
        return first.strftime("%d %b %Y")
    start = first.strftime("%b") if first.year == last.year else first.strftime("%b %Y")
    return f"{start} - {last.strftime('%b %Y')}"


def zipped(pages: dict[str, str], csv_text: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, html in pages.items():
            archive.writestr(name, html)
        archive.writestr("portfolio.csv", csv_text)
    return buffer.getvalue()


# --- page -------------------------------------------------------------------------------------

st.title("FundLens")
st.caption(
    "Look through your US funds and ETFs to the companies you really own, from the funds' own "
    "SEC N-PORT filings."
)
if "portfolio" not in st.session_state:
    set_portfolio(frame(DEMO.read_text(encoding="utf-8"), DEMO.name))

left, right = st.columns([3, 2], gap="large")
with left:
    st.subheader("1. Your portfolio")
    st.write(
        "Type a ticker and an amount in USD per row, paste a list, or start from a CSV or the demo."
    )
    edited = st.data_editor(
        st.session_state.portfolio,
        key=f"editor_{st.session_state.editor_version}",
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "ticker": st.column_config.TextColumn("Ticker", required=True, max_chars=10),
            "amount_usd": st.column_config.NumberColumn(
                "Amount (USD)", required=True, min_value=0.01, format="dollar"
            ),
        },
    )
with right:
    st.subheader("Start from")
    uploaded = st.file_uploader("A CSV with the columns ticker,amount_usd", type=["csv"])
    if uploaded is not None and st.session_state.get("uploaded") != uploaded.file_id:
        st.session_state.uploaded = uploaded.file_id  # load each upload once, then let it be edited
        try:
            set_portfolio(frame(uploaded.getvalue().decode("utf-8-sig"), uploaded.name))
            st.rerun()
        except (PortfolioError, UnicodeDecodeError) as error:
            st.error(f"Could not read {uploaded.name}: {error}")
    typed = st.text_area(
        "Or type a small portfolio, one fund per line",
        placeholder="VOO 10000\nQQQ 5000\nVTI, $2,000",
        height=120,
    )
    if st.button("Use this list", use_container_width=True, disabled=not typed.strip()):
        try:
            set_portfolio(frame_from(parse_typed_portfolio(typed, "The list")))
            st.rerun()
        except PortfolioError as error:
            st.error(str(error))
    b1, b2 = st.columns(2)
    if b1.button("Demo portfolio", use_container_width=True):
        set_portfolio(frame(DEMO.read_text(encoding="utf-8"), DEMO.name))
        st.rerun()
    if b2.button("Empty table", use_container_width=True):
        set_portfolio(
            pd.DataFrame({"ticker": pd.Series(dtype=str), "amount_usd": pd.Series(dtype=float)})
        )
        st.rerun()
    st.download_button(
        "Download this portfolio as CSV",
        as_csv(edited),
        file_name="portfolio.csv",
        mime="text/csv",
        use_container_width=True,
    )

st.subheader("2. Look through")
try:
    quarters = built_quarters()
except Exception as error:  # no database, no gold layer, or no access: say so on the page
    st.error(f"No data to look through ({config.env}): {error}")
    st.stop()
q_col, run_col, _ = st.columns([1, 1, 3])
quarter = q_col.selectbox("Holdings data set", quarters, help="SEC N-PORT quarter")
run_col.write("")  # lines the button up with the select box
if run_col.button("Run", type="primary", use_container_width=True):
    try:
        with st.spinner("Looking through your funds..."):
            st.session_state.run = run(as_csv(edited), quarter)
    except PortfolioError as error:
        st.error(str(error))

if done := st.session_state.get("run"):
    result = done["result"]
    looked = [p for p in result.positions if p.status == "ok"]
    st.subheader("3. Reports")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Portfolio", f"${result.total_usd:,.2f}")
    m2.metric("Funds looked through", f"{len(looked)} of {len(result.positions)}")
    m3.metric("Companies", f"{len(result.issuers):,}")
    dates = sorted({p.filing.report_date for p in looked if p.filing})
    m4.metric("Holdings as of", as_of_label(dates), help="The report dates of your funds' filings")
    if problems := [p for p in result.positions if p.status != "ok"]:
        st.warning(
            "Left out: "
            + ", ".join(f"{p.ticker} ({STATUS[p.status]})" for p in problems)
            + ". The Data quality page has the details."
        )
    st.write(
        "The report opens below; use its own menu (Overview, Exposure, ...) to move between "
        "its pages. Download:"
    )
    downloads = st.columns(len(TABS) + 1)
    downloads[0].download_button(
        "All (.zip)",
        zipped(done["pages"], done["csv"]),
        file_name=f"fundlens_{done['quarter']}.zip",
        mime="application/zip",
        use_container_width=True,
    )
    for column, (title, name) in zip(downloads[1:], TABS, strict=True):
        column.download_button(
            title,
            done["pages"][name],
            file_name=name,
            mime="text/html",
            key=name,
            use_container_width=True,
        )
    components.html(viewer(done["pages"]), height=1200, scrolling=True)

st.divider()
st.caption(
    f"Environment: {config.env} ({config.backend}). Data: SEC Form N-PORT data sets. "
    "Not investment advice."
)
