"""The web app's what-if views: inputs on the left, results on the right.

They only read the look-through of the last run (fundlens.whatif does the arithmetic), so a
changed input answers at once. Needs streamlit, which only the app installs.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from html import escape

import pandas as pd
import streamlit as st

from fundlens.engine import IssuerExposure, LookThrough
from fundlens.report import amount, fund_colours, pct, usd
from fundlens.resolve import ResolvedPosition, is_ticker
from fundlens.whatif import (
    CENT,
    LimitCheck,
    Scenario,
    add_weights,
    check_limit,
    compare,
    overlap_pct,
    price_change,
    rescale,
)

# ticker -> what the ticker resolves to, and the fund's companies (engine.look_up_fund)
FundLookup = Callable[[str], tuple[ResolvedPosition, list[IssuerExposure]]]

FALL, RISE = "#e15759", "#59a14f"
MAX_ROWS = 25  # companies listed above a limit
SCENARIO_ROWS = 15  # companies compared before and after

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


def signed_amount(value: Decimal) -> str:
    text = amount(value)
    return f"+{text}" if value > 0 and text != "0.00" else text


def signed_usd(value: Decimal) -> str:
    return f"{signed_amount(value)} USD"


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
    """Issuer key -> the name to pick it by; a name used by two companies also shows the key.

    Two companies without an LEI can still look the same then, so those are numbered as well.
    """
    names = Counter(x.issuer_name for x in issuers)
    labels: dict[str, str] = {}
    seen: Counter[str] = Counter()
    for x in issuers:
        label = x.issuer_name
        if names[label] > 1:
            label = f"{label} ({x.public_key})"
        seen[label] += 1
        labels[x.issuer_key] = label if seen[label] == 1 else f"{label} #{seen[label]}"
    return labels


def current_limit(result: LookThrough) -> LimitCheck | None:
    """The check against the limit typed in the Concentration limits view; None until one is set."""
    return limit_for(Scenario(result.total_usd, result.issuers))


def limit_for(holdings: Scenario) -> LimitCheck | None:
    value = st.session_state.get("limit_company")
    if value is None:
        return None
    return check_limit(holdings.issuers, holdings.total_usd, Decimal(str(value)))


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
                    ("Over by (USD)", "n"),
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
        amount(over),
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
            signed_usd(effect.effect_usd),
            signed_pct(effect.effect_pct),  # below the amount, so a large one is not cut off
            delta_color="off",
            delta_arrow="off",
            border=True,
        )
        after.metric("Portfolio after", usd(effect.total_after), border=True, height="stretch")
        largest = max(abs(f.effect_usd) for f in effect.by_fund)
        colour = FALL if change < 0 else RISE
        show_table(
            [("Through fund", ""), ("Held now (USD)", "n"), ("Effect (USD)", "n"), ("", "bars")],
            [
                (
                    f"<b>{escape(f.ticker)}</b>",
                    amount(f.held_usd),
                    signed_amount(f.effect_usd),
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


def scenario_view(
    result: LookThrough, run_id: str, lookup: FundLookup, max_funds: int | None = None
) -> None:
    """Other amounts per fund: before and after side by side."""
    inputs, results = st.columns([2, 3], gap="large")
    with inputs:
        rows = scenario_editor(result, run_id)
    with results:
        try:
            amounts = scenario_amounts(rows, max_funds)
        except ValueError as error:
            st.error(str(error))
            return
        scenario_results(result, amounts, lookup)


def scenario_editor(result: LookThrough, run_id: str) -> pd.DataFrame:
    """The table of amounts. It starts from the run's portfolio, and again after a new run."""
    state = st.session_state
    if state.get("scenario_run") != run_id:
        state.scenario_run = run_id
        state.scenario_rows = None
        state.scenario_open = False
    if not state.get("scenario_open"):
        # Not on the page before, or away while another view was open (Streamlit then drops the
        # table's edits): start a new table from the rows as they were last.
        state.scenario_open = True
        state.scenario_version = state.get("scenario_version", 0) + 1  # a new key: a new table
        if state.scenario_rows is None:
            now = [float(p.amount_usd) for p in result.positions]
            state.scenario_rows = pd.DataFrame(
                {"ticker": [p.ticker for p in result.positions], "now": now, "scenario": now}
            )
        state.scenario_start = state.scenario_rows
    st.write("Change the amounts under **Scenario**. To try another fund, add a row.")
    rows = st.data_editor(
        state.scenario_start,
        key=f"scenario_{state.scenario_version}",
        num_rows="dynamic",
        hide_index=True,
        width="stretch",
        disabled=["now"],
        column_config={
            "ticker": st.column_config.TextColumn("Ticker", max_chars=10),
            "now": st.column_config.NumberColumn("Now (USD)", default=0.0, format="accounting"),
            "scenario": st.column_config.NumberColumn(
                "Scenario (USD)", min_value=0, default=0.0, format="accounting"
            ),
        },
    )
    state.scenario_rows = rows
    if st.button("Back to my amounts"):
        state.scenario_run = None  # the next pass starts over, as after a new run
        st.rerun(scope="fragment")
    return rows


def scenario_amounts(rows: pd.DataFrame, max_funds: int | None = None) -> dict[str, Decimal]:
    """Ticker -> USD from the table's rows; an empty amount counts as 0, a blank row is skipped."""
    amounts: dict[str, Decimal] = {}
    for ticker, typed in zip(rows["ticker"], rows["scenario"], strict=True):
        name = "" if pd.isna(ticker) else str(ticker).strip().upper()
        value = Decimal(0) if pd.isna(typed) else Decimal(str(typed)).quantize(CENT)
        if not name:
            if value:
                raise ValueError(f"The row with {usd(value)} needs a ticker.")
            continue
        if not is_ticker(name):
            raise ValueError(f"Ticker {name!r} may only have letters, digits, dots and hyphens.")
        if name in amounts:
            raise ValueError(f"{name} is in the table more than once.")
        amounts[name] = value
    if max_funds and sum(1 for value in amounts.values() if value) > max_funds:
        raise ValueError(f"This free app compares at most {max_funds} funds at a time.")
    return amounts


def scenario_results(
    result: LookThrough, amounts: Mapping[str, Decimal], lookup: FundLookup
) -> None:
    before = Scenario(result.total_usd, result.issuers)
    now = {p.ticker: p.amount_usd for p in result.positions}
    if {t: a for t, a in amounts.items() if a} == now:
        st.info("Change an amount to see your portfolio before and after, side by side.")
        return
    if not any(amounts.values()):
        st.info("Every amount is 0, so there is nothing to compare.")
        return

    issuers = result.issuers
    added = [t for t, a in amounts.items() if a and t not in now]
    unknown = {p.ticker for p in result.positions if p.status != "ok"}
    for ticker in added:
        with st.spinner(f"Looking up {ticker}..."):
            position, held = lookup(ticker)
        if position.status == "ok":
            issuers = add_weights(issuers, held)
        else:
            unknown.add(ticker)
    after = rescale(issuers, amounts)

    if missing := [t for t, a in amounts.items() if a and t in unknown]:
        st.warning(
            f"Not looked through: {', '.join(missing)} (ticker not found, or no filing this "
            "quarter). The amount counts in the total, but not in any company."
        )
    limit_before, limit_after = limit_for(before), limit_for(after)
    total, companies, limits = st.columns(3)
    total.metric(
        "Scenario total",
        usd(after.total_usd, cents=False),
        change_text(after.total_usd - before.total_usd, signed_usd),
        delta_color="off",
        delta_arrow="off",
        border=True,
    )
    companies.metric(
        "Companies",
        f"{len(after.issuers):,}",
        change_text(len(after.issuers) - len(before.issuers), "{:+,}".format),
        delta_color="off",
        delta_arrow="off",
        border=True,
    )
    if limit_before and limit_after:
        limits.metric(
            f"Above your {limit_after.max_pct.normalize():f}% limit",
            f"{len(limit_after.breaches)}",
            change_text(len(limit_after.breaches) - len(limit_before.breaches), "{:+,}".format),
            delta_color="off",
            delta_arrow="off",
            border=True,
        )
    else:
        limits.metric(
            "Above your limit", "Not set", help="Set one under Concentration limits.", border=True
        )

    changes = compare(before.issuers, after.issuers)
    order = st.segmented_control(
        "Show",
        ["Largest companies", "Largest changes"],
        default="Largest companies",
        required=True,
        key="scenario_order",
        persist_state="session",
        label_visibility="collapsed",
    )
    if order == "Largest changes":
        changes = sorted(changes, key=lambda c: (-abs(c.change_usd), c.issuer_key))
    show_table(
        [("Company", ""), ("Before", "n"), ("After", "n"), ("Change (USD)", "n")],
        [
            (
                escape(c.issuer_name),
                share(c.before_pct, limit_before),
                share(c.after_pct, limit_after),
                signed_amount(c.change_usd),
            )
            for c in changes[:SCENARIO_ROWS]
        ],
    )
    notes = [
        f"% of the portfolio, {min(len(changes), SCENARIO_ROWS)} of {len(changes):,} companies."
    ]
    if limit_after:
        notes.append("Red: above your limit.")
    st.caption(" ".join(notes))
    show_overlap(after, amounts, [t for t in added if t not in unknown], unknown)


def change_text(change: Decimal | int, signed: Callable[..., str]) -> str:
    return signed(change) if change else "no change"


def share(value: Decimal, limit: LimitCheck | None) -> str:
    text = pct(value)
    above = limit is not None and value > limit.max_pct
    return f'<b style="color: {FALL}">{text}</b>' if above else text


def show_overlap(
    after: Scenario, amounts: Mapping[str, Decimal], added: Sequence[str], unknown: set[str]
) -> None:
    """Overlap compares what two funds hold, so other amounts leave it as it is."""
    if not added:
        st.caption("The overlap between your funds does not depend on the amounts: no change.")
        return
    funds = [t for t, a in amounts.items() if a and t not in unknown]
    pairs = [
        (new, other)
        for new in added
        for other in funds
        if other != new and not (other in added and other < new)  # two new funds: one row
    ]
    if pairs:
        st.markdown("**Overlap of the new funds**")
        show_table(
            [("Funds", ""), ("Overlap", "n")],
            [
                (f"{escape(a)} and {escape(b)}", pct(overlap_pct(after.issuers, a, b), 1))
                for a, b in pairs
            ],
        )
