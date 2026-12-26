import json
import re
import shutil
from pathlib import Path

import pytest

from fundlens.config import Config
from fundlens.ingest import ingest_quarter
from fundlens.lineage import build_graph, mermaid, model_dependencies, write_lineage

FIXTURES = Path(__file__).parent / "fixtures" / "nport_mini"


def test_dependencies_come_from_the_sql_and_skip_comments() -> None:
    sql = (
        "-- reads silver.not_this_one\n"
        'select * from bronze."SUBMISSION" s join silver.filing f using (x) -- gold.nor_this\n'
        "join silver.filing g using (y)"
    )
    assert model_dependencies(sql) == ["bronze.SUBMISSION", "silver.filing"]


def test_graph_links_files_to_gold(tmp_path: Path) -> None:
    config = Config(data_dir=tmp_path, raw_dir_override=FIXTURES)
    nodes = {n.id: n for n in build_graph(config)}
    assert nodes["bronze.FUND_REPORTED_HOLDING"].upstream == ["FUND_REPORTED_HOLDING.tsv"]
    assert set(nodes["silver.holding"].upstream) == {
        "bronze.FUND_REPORTED_HOLDING",
        "bronze.IDENTIFIERS",
    }
    assert set(nodes["gold.fund_issuer_weight"].upstream) == {"gold.fund_holding", "gold.issuer"}
    assert nodes["SUBMISSION.tsv"].depth == 0
    assert nodes["gold.fund_issuer_weight"].depth > nodes["gold.fund_holding"].depth


def test_page_is_self_contained_and_carries_stats(tmp_path: Path) -> None:
    data = tmp_path / "data"
    (data / "reference").mkdir(parents=True)
    shutil.copy(FIXTURES / "company_tickers_mf.json", data / "reference")
    config = Config(data_dir=data, reports_dir=tmp_path / "reports", raw_dir_override=FIXTURES)
    ingest_quarter(config)
    page = write_lineage(config).read_text()

    assert not re.search(r"""(src|href)=["']https?:""", page)  # nothing loaded from the web
    payload = page.split('id="lineage-data">', 1)[1].split("</script>", 1)[0]
    nodes = {n["id"]: n for n in json.loads(payload)}
    assert nodes["bronze.SUBMISSION"]["rows"] == 2
    assert ["dataset_quarter", "VARCHAR"] in nodes["bronze.SUBMISSION"]["columns"]
    assert nodes["gold.issuer"]["rows"] is None  # models not built in this test


def test_readme_diagram_matches_the_code(tmp_path: Path) -> None:
    readme = (Path(__file__).parents[1] / "README.md").read_text()
    if "<!-- lineage:start -->" not in readme:
        pytest.skip("README has no generated diagram (removed by Martin, 2026-12-26)")
    block = readme.split("<!-- lineage:start -->", 1)[1].split("<!-- lineage:end -->", 1)[0]
    expected = mermaid(build_graph(Config(data_dir=tmp_path, raw_dir_override=FIXTURES)))
    # If this fails, paste the output of `fundlens lineage --mermaid` into README.md.
    assert block.strip() == f"```mermaid\n{expected}\n```"
