"""The web app's what-if views: inputs on the left, results on the right.

They only read the look-through of the last run (fundlens.whatif does the arithmetic), so a
changed input answers at once. Needs streamlit, which only the app installs.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from decimal import Decimal
from html import escape

import streamlit as st

from fundlens.engine import IssuerExposure, LookThrough
from fundlens.report import fund_colours, pct, usd
from fundlens.whatif import LimitCheck, check_limit, price_change

FALL, RISE = "#e15759", "#59a14f"
MAX_ROWS = 25  # companies listed in a table

# Inherits the app's text colour, and the lines are half-transparent grey: right in light and dark.
TABLE_CSS = """<style>
.fl { border-collapse: collapse; width: 100%; font-size: 0.95rem; }
.fl th, .fl td { padding: 7px 10px; border: 0; border-bottom: 1px solid rgba(128, 140, 155, .3);
                 text-align: left; }
.fl th { font-weight: 400; font-size: .85rem; opacity: .75; }
.fl .n { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.fl .bars { width: 34%; }
.fl .bar { display: flex; height: 14px; border-radius: 3px; overflow: hidden; }
.fl .bar div { height: 100%; }
.fl-key { font-size: .85rem; margin: 0; }
.fl-key span { margin-right: 14px; white-space: nowrap; }
.fl-key i { display: inline-block; width: 10px; height: 10px; border-radius: 2px;
             margin-right: 6px; }
</style>"""


def signed_usd(value: Decimal) -> str:
    text = usd(value)
    return f"+{text}" if value > 0 and text != "$0.00" else text


def signed_pct(value: Decimal) -> str:
    text = pct(value)
    return f"+{text}" if value > 0 and text != "0.00%" else text


def bar(parts: Sequence[tuple[Decimal, str, str]], full: Decimal) -> str:
    """A bar of coloured parts (value, colour, tooltip); a total of `full` fills the cell."""
    cells = "".join(
        f'<div style="width: {float(value / full * 100) if full else 0:.2f}%; '
        f'background: {colour}" title="{escape(tip)}"></div>'
        for value, colour, tip in parts
    )
    return f'<div class="bar">{cells}</div>'


def show_table(headers: Sequence[tuple[str, str]], rows: Sequence[Sequence[str]]) -> None:
    """headers are (title, CSS class); cells are HTML, so the caller escapes names."""
    head = "".join(f'<th class="{css}">{title}</th>' for title, css in headers)
    body = "".join(
        "<tr>"
        + "".join(
            f'<td class="{css}">{cell}</td>' for cell, (_, css) in zip(row, headers, strict=True)
        )
        + "</tr>"
        for row in rows
    )
    st.html(f'{TABLE_CSS}<table class="fl"><tr>{head}</tr>{body}</table>')


def show_fund_key(colours: dict[str, str]) -> None:
    items = "".join(
        f'<span><i style="background: {colour}"></i>{escape(ticker)}</span>'
        for ticker, colour in colours.items()
    )
    st.html(f'{TABLE_CSS}<p class="fl-key">{items}</p>')


def company_labels(issuers: Sequence[IssuerExposure]) -> dict[str, str]:
    """Issuer key -> the name to pick it by; a name used by two companies also shows the key."""
    names = Counter(x.issuer_name for x in issuers)
    return {
        x.issuer_key: x.issuer_name
        if names[x.issuer_name] == 1
        else f"{x.issuer_name} ({x.issuer_key})"
        for x in issuers
    }


def current_limit(result: LookThrough) -> LimitCheck | None:
    """The check against the limit typed in the Limits view; None until one is set."""
    value = st.session_state.get("limit_company")
    if value is None:
        return None
    return check_limit(result.issuers, result.total_usd, Decimal(str(value)))


def breach_text(check: LimitCheck) -> str:
    count = len(check.breaches)
    if not count:
        return f"No company is above your {check.max_pct.normalize():f}% limit"
    companies = "1 company is" if count == 1 else f"{count:,} companies are"
    return f"{companies} above your {check.max_pct.normalize():f}% limit"


def limits_view(result: LookThrough) -> None:
    """The companies above the user's own limit, by how much, and through which funds."""
    inputs, results = st.columns([1, 2], gap="large")
    with inputs:
        st.number_input(
            "Max % of the portfolio in one company",
            min_value=0.1,
            max_value=100.0,
            value=None,
            step=0.5,
            format="%g",
            key="limit_company",
            placeholder="For example 5",
            help="Empty means no limit. Kept until you close the browser tab.",
            persist_state="session",
        )
    with results:
        check = current_limit(result)
        if check is None:
            st.info("Type a limit to see which companies are above it, and through which funds.")
            return
        st.markdown(f"#### {breach_text(check)}")
        if check.breaches:
            colours = fund_colours(f.ticker for f in result.funds)
            show_table(
                [
                    ("Company", ""),
                    ("Now", "n"),
                    ("Over by", "n"),
                    ("Most through", ""),
                    ("Through funds", "bars"),
                ],
                [limit_row(b.issuer, b.over_usd, colours) for b in check.breaches[:MAX_ROWS]],
            )
            show_fund_key(colours)
        if (more := len(check.breaches) - MAX_ROWS) > 0:
            st.caption(f"And {more:,} more, all smaller than these.")
        if near := check.closest_below:
            st.caption(
                f"Closest below the limit: {near.issuer_name}, {pct(near.pct_of_portfolio)}."
            )


def limit_row(issuer: IssuerExposure, over: Decimal, colours: dict[str, str]) -> tuple[str, ...]:
    top, top_usd = max(issuer.by_fund.items(), key=lambda item: item[1])
    parts = [
        (issuer.by_fund[t], colour, f"{t} {usd(issuer.by_fund[t])}")
        for t, colour in colours.items()
        if t in issuer.by_fund
    ]
    return (
        escape(issuer.issuer_name),
        pct(issuer.pct_of_portfolio),
        usd(over),
        f"{escape(top)} ({pct(top_usd / issuer.usd * 100, 0)})",
        bar(parts, issuer.usd),
    )


def price_view(result: LookThrough) -> None:
    """One company's shares fall or rise: the effect in money, and through which funds."""
    if not result.issuers:
        st.info("No company to choose: none of the funds could be looked through.")
        return
    labels = company_labels(result.issuers)
    if st.session_state.get("price_company") not in labels:
        st.session_state.price_company = result.issuers[0].issuer_key  # the largest one
    inputs, results = st.columns([1, 2], gap="large")
    with inputs:
        key = st.selectbox(
            "Company",
            list(labels),
            key="price_company",
            format_func=labels.__getitem__,
            help="Largest first. Click and type to search.",
            persist_state="session",  # keeps the choice while another view is open
        )
        change = st.slider(
            "Change in its share price",
            -100,
            100,
            -20,
            key="price_change",
            format="%d%%",
            persist_state="session",
        )
    issuer = next(x for x in result.issuers if x.issuer_key == key)
    effect = price_change(issuer, result.total_usd, Decimal(change))
    with results:
        money, after = st.columns(2)
        money.metric(
            "Effect on your portfolio",
            f"{signed_usd(effect.effect_usd)} ({signed_pct(effect.effect_pct)})",
            border=True,
        )
        after.metric("Portfolio after", usd(effect.total_after), border=True)
        largest = max(abs(f.effect_usd) for f in effect.by_fund)
        colour = FALL if change < 0 else RISE
        show_table(
            [("Through fund", ""), ("Held now", "n"), ("Effect", "n"), ("", "bars")],
            [
                (
                    f"<b>{escape(f.ticker)}</b>",
                    usd(f.held_usd),
                    signed_usd(f.effect_usd),
                    bar([(abs(f.effect_usd), colour, signed_usd(f.effect_usd))], largest),
                )
                for f in effect.by_fund
            ],
        )
        st.caption(
            f"You hold {usd(issuer.usd)} of {escape(issuer.issuer_name)}, "
            f"{pct(issuer.pct_of_portfolio)} of your portfolio. Only this company moves here; "
            "in a real fall or rise, others often move too."
        )
