"""Column-level lineage: the tags on a toy model, then the real models traced from their SQL."""

import json
import re
import shutil
from pathlib import Path

import duckdb
import pytest

from fundlens.column_lineage import (
    Column,
    build_tables,
    check_preserved,
    trace_models,
    write_column_lineage,
)
from fundlens.config import Config
from fundlens.ingest import ingest_quarter
from tests.test_transform import HEADERS

FIXTURES = Path(__file__).parent / "fixtures" / "nport_mini"
REAL_DATABASE = Path(__file__).parents[1] / "data" / "nport.duckdb"


def _toy(tmp_path: Path, sql: str) -> dict[str, Column]:
    (tmp_path / "silver").mkdir()
    (tmp_path / "silver" / "01_toy.sql").write_text(sql)
    traced = trace_models({"T": ["ID", "NAME", "AMOUNT"], "U": ["ID", "LABEL"]}, "x.json", tmp_path)
    return {c.name: c for c in traced["silver.toy"]}


def test_each_kind_of_column_gets_its_tag(tmp_path: Path) -> None:
    cols = _toy(
        tmp_path,
        "with u2 as (select ID, upper(LABEL) as label from bronze.U)\n"
        "select t.ID as id, t.NAME as title, cast(t.AMOUNT as decimal(18, 2)) as amount,\n"
        "       u2.label, t.AMOUNT * 2 as doubled, cast($quarter as varchar) as dataset_quarter,\n"
        "       count(*) over () as n\n"
        "from bronze.T t left join u2 on u2.ID = t.ID",
    )
    assert cols["id"].kind == "passed through" and cols["id"].sources == [["bronze.T", "ID"]]
    assert cols["title"].kind == "renamed" and cols["title"].sources == [["bronze.T", "NAME"]]
    assert cols["amount"].kind == "cast"
    assert cols["doubled"].kind == "computed" and cols["doubled"].formula == "t.amount * 2"
    assert cols["dataset_quarter"].kind == "constant" and cols["dataset_quarter"].sources == []
    assert cols["n"].kind == "computed" and cols["n"].sources == [["bronze.T", "*"]]
    # The label is computed inside the CTE and joined in; the hop through the CTE is kept.
    label = cols["label"]
    assert label.kind == "computed" and label.sources == [["bronze.U", "LABEL"]]
    assert [s.at for s in label.steps] == ["u2"] and "upper(" in label.steps[0].sql
    assert label.joined.startswith("LEFT JOIN u2")
    assert not cols["id"].joined


def _config(root: Path) -> Config:
    """Header-only files with every column the models read (the mini fixture has fewer)."""
    raw, data = root / "raw", root / "data"
    raw.mkdir()
    for table, header in HEADERS.items():
        (raw / f"{table}.tsv").write_text("\t".join(header) + "\n", encoding="utf-8")
    (data / "reference").mkdir(parents=True)
    shutil.copy(FIXTURES / "company_tickers_mf.json", data / "reference")
    return Config(data_dir=data, reports_dir=root / "reports", raw_dir_override=raw)


@pytest.fixture(scope="module")
def tables(tmp_path_factory: pytest.TempPathFactory) -> dict:
    built = build_tables(_config(tmp_path_factory.mktemp("lineage")))
    check_preserved(built)  # every source is itself a traced column
    return {t.id: t for t in built}


def _col(tables: dict, table: str, column: str) -> Column:
    return next(c for c in tables[table].columns if c.name == column)


def test_real_models_trace_back_to_bronze(tables: dict) -> None:
    pct = _col(tables, "silver.holding", "percentage")
    assert pct.kind == "cast" and pct.sources == [["bronze.FUND_REPORTED_HOLDING", "PERCENTAGE"]]
    isin = _col(tables, "silver.holding", "isin")
    assert isin.kind == "computed" and isin.joined
    assert isin.sources == [["bronze.IDENTIFIERS", "IDENTIFIER_ISIN"]]
    as_of = _col(tables, "gold.fund_holding", "as_of_date")
    assert as_of.kind == "renamed" and as_of.sources == [["gold.latest_filing", "report_date"]]
    key = _col(tables, "gold.fund_holding", "issuer_key")
    assert ["silver.cusip6_crosswalk", "lei"] in key.sources
    assert ["silver.holding", "issuer_lei"] in key.sources
    weight = _col(tables, "gold.fund_issuer_weight", "weight_pct")
    assert weight.kind == "computed" and weight.formula == "sum(h.percentage)"
    assert "03_exposure.sql" in weight.engine
    name = _col(tables, "gold.fund_issuer_weight", "issuer_name")
    assert name.kind == "passed through" and name.sources == [["gold.issuer", "issuer_name"]]
    assert "gold.issuer" in name.joined
    rows = _col(tables, "gold.fund_issuer_weight", "holding_rows")
    assert rows.sources == [["gold.fund_holding", "*"]]


def test_every_model_column_reaches_bronze_or_is_set_in_sql(tables: dict) -> None:
    def ends(table: str, column: str) -> set[str]:
        if column == "*":
            return {"row count"}
        if tables[table].layer in ("bronze", "ref"):
            return {tables[table].layer}
        c = _col(tables, table, column)
        found = set().union(*(ends(t, s) for t, s in c.sources)) if c.sources else set()
        return found or {"constant"}

    for t in tables.values():
        if t.layer in ("silver", "gold"):
            for c in t.columns:
                assert ends(t.id, c.name) <= {"bronze", "ref", "constant", "row count"}, (
                    t.id,
                    c.name,
                )
    assert tables["bronze.SUBMISSION"].depth == 0 and tables["gold.fund_issuer_weight"].depth == 5


@pytest.mark.skipif(not REAL_DATABASE.exists(), reason="needs the built 2026q3 database")
def test_traced_columns_match_the_built_tables(tables: dict) -> None:
    with duckdb.connect(str(REAL_DATABASE), read_only=True) as con:
        for t in tables.values():
            if t.layer in ("silver", "gold"):
                schema, name = t.id.split(".")
                built = [r[0] for r in con.execute(
                    "select column_name from information_schema.columns "
                    "where table_schema = ? and table_name = ? order by ordinal_position",
                    [schema, name],
                ).fetchall()]  # fmt: skip
                assert [c.name for c in t.columns] == built, t.id


def test_page_is_new_file_and_self_contained(tmp_path: Path) -> None:
    config = _config(tmp_path)
    ingest_quarter(config)
    output = write_column_lineage(config)

    assert output.name == "lineage_columns.html"
    assert not (output.parent / "lineage.html").exists()  # the table page is left alone
    page = output.read_text()
    assert not re.search(r"""(src|href)=["']https?:""", page)
    payload = page.split('id="lineage-data">', 1)[1].split("</script>", 1)[0]
    by_id = {t["id"]: t for t in json.loads(payload)}
    assert by_id["bronze.SUBMISSION"]["rows"] == 0  # header-only files
    assert by_id["bronze.SUBMISSION"]["columns"][0]["type"] == "VARCHAR"


def test_page_from_a_session_needs_no_raw_files(tmp_path: Path) -> None:
    """As in a run and in the app: headers, types and rows all come from the database."""
    from fundlens.backend import DuckDBBackend

    config = _config(tmp_path)
    ingest_quarter(config)
    from_files = json.loads(
        write_column_lineage(config)
        .read_text()
        .split('id="lineage-data">', 1)[1]
        .split("</script>")[0]
    )
    for raw in config.raw_dir.glob("*.tsv"):
        raw.unlink()  # the session path must not read them
    with DuckDBBackend(config.database_path).session(read_only=True) as session:
        page = write_column_lineage(config, tmp_path / "run" / "lineage_columns.html", session)
    text = page.read_text()
    assert 'href="lineage.html"' not in text  # no table page next to a run's reports
    from_session = json.loads(text.split('id="lineage-data">', 1)[1].split("</script>", 1)[0])
    for t in from_files + from_session:
        if t["layer"] == "bronze":
            t.pop("sql")  # the load statement needs the file; without it, a one-line note
    assert from_session == from_files
