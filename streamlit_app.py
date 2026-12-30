"""FundLens web app: enter a portfolio, look through it, read and download the reports.

Run locally (dev, DuckDB):   .venv/bin/streamlit run streamlit_app.py
Run against Databricks:      FUNDLENS_ENV=prod .venv/bin/streamlit run streamlit_app.py
On Streamlit Community Cloud:  FUNDLENS_ENV=web (set in the app's secrets): DuckDB, on a data file
                             that the app downloads (docs/cloud.md).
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
import threading
import uuid
import zipfile
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))  # the app runs from the repository files, not a wheel

import pandas as pd  # noqa: E402  (imports after the path change above)
import streamlit as st  # noqa: E402
import streamlit.components.v1 as components  # noqa: E402

st.set_page_config(page_title="FundLens", page_icon="🔍", layout="wide")

from fundlens import app_views  # noqa: E402
from fundlens.backend import Backend, DuckDBBackend, backend_for  # noqa: E402
from fundlens.cli import parse_config  # noqa: E402
from fundlens.column_lineage import write_column_lineage  # noqa: E402
from fundlens.engine import look_through, look_up_fund  # noqa: E402
from fundlens.published import download  # noqa: E402
from fundlens.report import usd, write_reports  # noqa: E402
from fundlens.resolve import (  # noqa: E402
    PortfolioError,
    Position,
    parse_portfolio,
    parse_typed_portfolio,
)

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
DOWNLOADS = Path(tempfile.gettempdir()) / "fundlens"  # writable on every host


@st.cache_resource(ttl="6h", show_spinner="Loading the fund data...")
def backend() -> Backend:
    """Where the queries run. The hosted app looks for a newer data file every 6 hours."""
    if config.data_url:
        return DuckDBBackend(download(config.data_url, DOWNLOADS))
    return backend_for(config)


@st.cache_resource
def one_at_a_time() -> threading.Lock:
    """One lock for all visitors: a look-through of large funds needs a lot of memory for a moment,
    so on the hosted app's small machine they queue instead of running side by side."""
    return threading.Lock()


@st.cache_data(ttl=600, show_spinner=False)
def built_quarters() -> list[str]:
    """Quarters with a built gold layer, newest first (cached for 10 minutes)."""
    with backend().session() as session:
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
    if config.data_url:  # the data file has no bronze or silver to trace, but brings the page
        with backend().session(read_only=True) as session:
            sql = "select html from app.lineage_page where dataset_quarter = $quarter"
            return session.query(sql, {"quarter": quarter})[0][0]
    with tempfile.TemporaryDirectory() as folder, backend().session(read_only=True) as session:
        run_config = dataclasses.replace(config, quarter=quarter)  # a copy with one field changed
        path = write_column_lineage(run_config, Path(folder) / LINEAGE, session)
        return path.read_text(encoding="utf-8")


def run(text: str, quarter: str) -> dict:
    positions = parse_portfolio(text, "your portfolio")
    if config.max_funds and len(positions) > config.max_funds:
        raise PortfolioError(
            f"This free app looks through at most {config.max_funds} funds at a time; "
            f"your portfolio has {len(positions)}."
        )
    with one_at_a_time():
        return look_through_and_report(text, positions, quarter)


def look_through_and_report(text: str, positions: list[Position], quarter: str) -> dict:
    with backend().session(read_only=True) as session:
        result = look_through(session, positions, quarter)
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder)
        (out / LINEAGE).write_text(lineage_page(quarter), encoding="utf-8")
        write_reports(result, out, out / LINEAGE)
        pages = {
            name: (out / name).read_text(encoding="utf-8") for name in [*REPORT_FILES, LINEAGE]
        }
    run_id = uuid.uuid4().hex  # tells a new run from the last one, also with the same portfolio
    return {"id": run_id, "quarter": quarter, "result": result, "pages": pages, "csv": text}


# The reports link to each other by file name (exposure.html, ...). Inside the app they live in one
# frame with no files behind it, so a small script swaps in the linked page instead.
NAVIGATE = r"""<script>
(function () {
  var pages = window.__fundlensPages;
  // Light or dark: follow the app around the frame, also when it is switched (Streamlit then gives
  // its container a new class). A report in a tab of its own keeps the theme it was opened with.
  var root = document.documentElement;
  var app = window.frameElement && window.parent.document.querySelector(".stApp");
  function applyTheme() {
    if (app) {
      var rgb = window.parent.getComputedStyle(app).backgroundColor.match(/[\d.]+/g).map(Number);
      window.__fundlensTheme = rgb[0] + rgb[1] + rgb[2] < 384 ? "dark" : "light";
    }
    window.__fundlensTheme = window.__fundlensTheme || root.dataset.theme || "light";
    root.dataset.theme = window.__fundlensTheme;
  }
  applyTheme();
  if (app) {
    if (window.__fundlensThemeWatch) window.__fundlensThemeWatch.disconnect();  // previous page's
    window.__fundlensThemeWatch = new MutationObserver(applyTheme);
    window.__fundlensThemeWatch.observe(app, { attributes: true, attributeFilter: ["class"] });
  }
  window.__fundlensBlobs = window.__fundlensBlobs || {};  // page addresses, kept per window
  // Added again by every page: document.open() below drops all listeners, this one included.
  document.addEventListener("click", function (event) {
    var link = event.target.closest("a[data-page]");
    if (!link || link.target === "_blank" || event.ctrlKey || event.metaKey || event.shiftKey) {
      return;  // new tabs open the link's own address (below)
    }
    event.preventDefault();
    var target = link.dataset.page.split("#");
    document.open();
    document.write(pages[target[0]]);
    document.close();
    if (target[1]) setTimeout(function () { location.hash = target[1]; }, 0);
    else window.scrollTo(0, 0);
  });
  // Inside the app the pages have no address of their own, so "Open in new tab" would find
  // nothing. Each link gets one: its page as a blob, carrying the other pages along (the lineage
  // page needs none). Made when the pointer or keyboard first reaches the link.
  function address(name) {
    var key = name + " " + window.__fundlensTheme;
    if (!window.__fundlensBlobs[key]) {
      var html = pages[name].replace("<html", '<html data-theme="' + window.__fundlensTheme + '"');
      if (name !== "lineage_columns.html") {
        var data = JSON.stringify(pages).replace(/</g, "\\u003c");  // no tag can end the script
        var bootstrap = "<script>window.__fundlensPages = " + data + ";<\/script>";
        // a function, as a replacement string would read "$&" and the like in the data
        html = html.replace("<head>", function () { return "<head>" + bootstrap; });
      }
      var blob = new Blob([html], { type: "text/html;charset=utf-8" });
      window.__fundlensBlobs[key] = URL.createObjectURL(blob);
    }
    return window.__fundlensBlobs[key];
  }
  document.querySelectorAll("a[href]").forEach(function (link) {
    var href = link.getAttribute("href").split("#");
    if (!pages[href[0]]) return;
    link.dataset.page = link.getAttribute("href");
    var give = function () { link.href = address(href[0]) + (href[1] ? "#" + href[1] : ""); };
    if (link.target === "_blank") give();
    ["mousedown", "focus", "touchstart"].forEach(function (e) {
      link.addEventListener(e, give);
    });
  });
  // Size the app's frame to the page, so there is one scrollbar and no blank space.
  // The body's own height, not scrollHeight: scrollHeight never drops below the frame's
  // current height, so a shorter page would keep the longer page's height.
  // Streamlit puts the frame in a box with the height given in Python, and the
  // footer is placed after that box, so the box gets the same height as the frame. The box
  // sits in a flex column with that height as its flex-basis, so the basis changes too.
  var frame = window.frameElement;
  if (frame) {
    var fit = function () {
      var height = Math.ceil(document.body.getBoundingClientRect().height + 40) + "px";
      frame.style.height = height;
      var box = frame.parentElement;
      if (box) {
        box.style.height = height;
        box.style.flexBasis = height;
      }
    };
    fit();
    new ResizeObserver(fit).observe(document.body);
  }
})();
</script>"""


def viewer(pages: dict[str, str]) -> str:
    """The overview page, with every report page carried along for in-frame navigation."""
    with_nav = {  # the lineage page opens in a tab of its own, so it does without the script
        name: html if name == LINEAGE else html.replace("</body>", NAVIGATE + "</body>")
        for name, html in pages.items()
    }
    data = json.dumps(with_nav).replace("<", "\\u003c")  # no "<" at all: nothing ends the script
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


@st.cache_data(ttl=3600, max_entries=20, show_spinner=False)
def fund(ticker: str, quarter: str) -> tuple:
    """A fund outside the portfolio, for a scenario; cached, so trying other amounts is quick."""
    with one_at_a_time(), backend().session(read_only=True) as session:
        return look_up_fund(session, ticker, quarter)


def reports_view(done: dict) -> None:
    note, download = st.columns([3, 1], vertical_alignment="center")
    note.write("The report opens below; use its own menu to move between its pages.")
    download.download_button(  # one zip: the pages link to each other, so they travel together
        "Download report (.zip)",
        zipped(done["pages"], done["csv"]),
        file_name=f"fundlens_{done['quarter']}.zip",
        mime="application/zip",
        help="All report pages, the lineage page and your portfolio as CSV. Open index.html.",
        use_container_width=True,
    )
    components.html(viewer(done["pages"]), height=900)  # the frame then grows to fit its page


VIEWS = {  # name in the switch -> what it shows
    "Reports": reports_view,
    "Concentration limits": lambda done: app_views.limits_view(done["result"]),
    "Stress test": lambda done: app_views.price_view(done["result"]),
    "What-if": lambda done: app_views.scenario_view(
        done["result"],
        done["id"],
        lambda ticker: fund(ticker, done["quarter"]),
        config.max_funds,
    ),
}
QUESTIONS = {  # the line above a view: what it answers
    "Concentration limits": "Which companies are above your limit?",
    "Stress test": "What if a company's share price falls or rises?",
    "What-if": "What if you change the amounts in your funds?",
}


@st.fragment  # a changed input re-runs only this function, not the whole page
def results(done: dict) -> None:
    switch, limit = st.columns([3, 2], vertical_alignment="center")
    view = switch.segmented_control(
        "View", list(VIEWS), default="Reports", required=True, label_visibility="collapsed"
    )
    check = app_views.current_limit(done["result"])
    if check and view in ("Reports", "Stress test"):  # the other two say it themselves
        limit.badge(
            app_views.breach_text(check),
            icon=":material/warning:" if check.breaches else ":material/check:",
            color="orange" if check.breaches else "green",
        )
    if view != "What-if":
        st.session_state.scenario_open = False  # its table starts again from its last rows
    if question := QUESTIONS.get(view):
        st.markdown(f"**{question}**")
    VIEWS[view](done)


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
                "Amount (USD)", required=True, min_value=0.01, format="accounting"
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
    # A form sends the text box's current value with the button, so one click is enough
    # (outside a form the value only arrives when the box loses focus).
    with st.form("typed", border=False):
        typed = st.text_area(
            "Or type a small portfolio, one fund per line: ticker,amount in USD",
            placeholder="VOO,10000\nQQQ,5000\nVTI,2000",
            height=120,
            help="A space or tab instead of the comma works too, and so do $ and thousands "
            "separators: VOO 10,000 or VOO,$10000.",
        )
        use_list = st.form_submit_button("Use this list", use_container_width=True)
    if use_list and typed.strip():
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
    st.subheader("3. Results")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Portfolio", usd(result.total_usd))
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
    results(done)

st.divider()
data_set = f", {quarter[:4]} {quarter[4:].upper()}" if quarter else ""  # "2026q3": "2026 Q3"
# Which database a developer is looking at; it means nothing to a visitor of the public app.
where = "" if config.data_url else f" Environment: {config.env} ({config.backend})."
st.caption(f"Data: SEC N-PORT filings{data_set}. Not investment advice.{where}")
