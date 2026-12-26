import shutil
from pathlib import Path

import pytest

from fundlens.config import Config
from fundlens.ingest import ingest_quarter
from fundlens.profile import PROFILE_SQL_DIR, load_queries, markdown_table, profile_quarter

FIXTURES = Path(__file__).parent / "fixtures" / "nport_mini"


@pytest.fixture
def loaded(tmp_path: Path) -> Config:
    data = tmp_path / "data"
    (data / "reference").mkdir(parents=True)
    shutil.copy(FIXTURES / "company_tickers_mf.json", data / "reference")
    config = Config(data_dir=data, quarter="2026q3", raw_dir_override=FIXTURES)
    ingest_quarter(config)
    return config


def test_every_query_has_a_title_and_why() -> None:
    queries = load_queries()
    assert len(queries) == len(list(PROFILE_SQL_DIR.glob("*.sql")))
    assert all(q.title and q.why for q in queries)


def test_profile_runs_every_query_and_keeps_the_summary(loaded: Config, tmp_path: Path) -> None:
    summary = tmp_path / "summary.md"
    summary.write_text("## Summary\n\nHand-written text.\n")
    output = profile_quarter(loaded, output=tmp_path / "profile.md", summary_file=summary)

    text = output.read_text()
    assert text.startswith("# Data profile: N-PORT 2026q3")
    assert "Hand-written text." in text
    for q in load_queries():
        assert f"<code>sql/profile/{q.name}.sql</code>" in text
    # Fixture: 2 filings of one series on the same report date, the second an amendment.
    assert "| 3 amendment beats original decides | 1 |" in text


def test_markdown_table_formats_numbers() -> None:
    table = markdown_table(["name", "rows", "pct"], [("a|b", 1234567, 81.2), ("c", None, 0.12345)])
    assert table.splitlines() == [
        "| name | rows | pct |",
        "|---|---:|---:|",
        "| a\\|b | 1,234,567 | 81.2 |",
        "| c |  | 0.1235 |",
    ]


def test_markdown_table_without_rows() -> None:
    assert markdown_table(["a"], []) == "_No rows._"
