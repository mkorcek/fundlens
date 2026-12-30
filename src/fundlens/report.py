"""Render a look-through as self-contained HTML reports (inline CSS and JS, no network).

Writes index.html, exposure.html, overlap.html and data_quality.html. All numbers come from the
engine's dataclasses; this module only formats them.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from fundlens.engine import FundOverlap, LookThrough

TEMPLATES_DIR = Path(__file__).parent / "templates"
REPORTS: tuple[str, ...] = ("index", "exposure", "overlap", "data_quality")
TOP_ISSUERS = 25
# Tableau 10: distinct, colour-blind-friendly hues for up to ten funds; they repeat after that.
FUND_COLOURS = (
    "#4e79a7",
    "#f28e2b",
    "#59a14f",
    "#e15759",
    "#76b7b2",
    "#edc948",
    "#b07aa1",
    "#ff9da7",
    "#9c755f",
    "#bab0ac",
)


def amount(value: Decimal | float | int, cents: bool = True) -> str:
    """An amount without its currency, for a table whose header says "(USD)"."""
    places = 2 if cents else 0
    text = f"{abs(value):,.{places}f}"
    return f"-{text}" if value < 0 and round(abs(value), places) else text  # no "-0.00"


def usd(value: Decimal | float | int, cents: bool = True) -> str:
    """An amount that stands alone, in a sentence or a tile."""
    return f"{amount(value, cents)} USD"


def pct(value: Decimal | float | int, places: int = 2) -> str:
    text = f"{value:,.{places}f}%"
    return text[1:] if text.startswith("-") and not round(abs(value), places) else text  # no -0.00%


def fund_colours(tickers: Iterable[str]) -> dict[str, str]:
    """Ticker -> colour, in the portfolio's order, so a fund has one colour everywhere."""
    return {t: FUND_COLOURS[i % len(FUND_COLOURS)] for i, t in enumerate(tickers)}


def edgar_url(cik: str, accession_number: str) -> str:
    return (
        f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession_number.replace('-', '')}/"
    )


@dataclass(frozen=True)
class OverlapCell:
    overlap: FundOverlap | None  # None on the diagonal
    shade: float  # 0..1, for the cell background


def overlap_matrix(result: LookThrough) -> list[list[OverlapCell]]:
    pairs = {}
    for o in result.overlaps:
        pairs[(o.fund_a, o.fund_b)] = pairs[(o.fund_b, o.fund_a)] = o
    tickers = [f.ticker for f in result.funds]
    return [
        [
            OverlapCell(pairs.get((a, b)), float(pairs[(a, b)].overlap_pct) / 100 if a != b else 1)
            for b in tickers
        ]
        for a in tickers
    ]


def environment() -> Environment:
    env = Environment(
        loader=FileSystemLoader(TEMPLATES_DIR),
        autoescape=select_autoescape(enabled_extensions=("html", "j2")),
        undefined=StrictUndefined,  # a typo in a template fails loudly instead of printing ""
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters.update(amount=amount, usd=usd, pct=pct, edgar_url=edgar_url)
    return env


def write_reports(result: LookThrough, out_dir: Path, lineage: Path | None = None) -> list[Path]:
    """The report pages; lineage, if given, is the column lineage page that the footer links."""
    env = environment()
    context = {
        "r": result,
        "generated": date.today(),
        "fund_colour": fund_colours(f.ticker for f in result.funds),
        "top": result.issuers[:TOP_ISSUERS],
        "top_max": max((x.usd for x in result.issuers[:TOP_ISSUERS]), default=Decimal(1)),
        "matrix": overlap_matrix(result),
        "lineage": lineage.name if lineage else None,
        "errors": [f for f in result.findings if f.severity == "error"],
        "warnings": [f for f in result.findings if f.severity == "warning"],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name in REPORTS:
        path = out_dir / f"{name}.html"
        path.write_text(env.get_template(f"{name}.html.j2").render(page=name, **context), "utf-8")
        written.append(path)
    return written
