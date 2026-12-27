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
from fundlens.report import pct, usd
from fundlens.whatif import price_change

FALL, RISE = "#e15759", "#59a14f"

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


def company_labels(issuers: Sequence[IssuerExposure]) -> dict[str, str]:
    """Issuer key -> the name to pick it by; a name used by two companies also shows the key."""
    names = Counter(x.issuer_name for x in issuers)
    return {
        x.issuer_key: x.issuer_name
        if names[x.issuer_name] == 1
        else f"{x.issuer_name} ({x.issuer_key})"
        for x in issuers
    }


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
