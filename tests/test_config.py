from pathlib import Path

import pytest
import yaml

from fundlens.cli import parse_config
from fundlens.config import (
    DEFAULT_QUARTER,
    Config,
    SettingsError,
    config_from_settings,
    load_environment,
    validate_quarter,
)


def test_defaults() -> None:
    config = Config()
    assert config.quarter == DEFAULT_QUARTER
    assert config.raw_dir == config.data_dir / "raw" / DEFAULT_QUARTER
    assert config.database_path.name == "nport.duckdb"


@pytest.mark.parametrize("quarter", ["2026q3", "2026Q3", " 2025q1 "])
def test_validate_quarter_accepts(quarter: str) -> None:
    assert validate_quarter(quarter) == quarter.strip().lower()


@pytest.mark.parametrize("quarter", ["2026q5", "26q3", "2026-q3", ""])
def test_validate_quarter_rejects(quarter: str) -> None:
    with pytest.raises(ValueError):
        validate_quarter(quarter)


REPO_SETTINGS = Path(__file__).parents[1] / "fundlens.yaml"


def test_cli_overrides(tmp_path: Path) -> None:
    config = parse_config(
        ["--data-dir", str(tmp_path), "--quarter", "2025Q4"],
        local_path=tmp_path / "absent.yaml",
    )
    assert config.data_dir == tmp_path
    assert config.quarter == "2025q4"
    assert config.raw_dir == tmp_path / "raw" / "2025q4"


def test_duckdb_importable() -> None:
    import duckdb

    assert duckdb.sql("select 42").fetchone() == (42,)


def test_dev_is_the_default_and_matches_the_old_defaults(tmp_path: Path) -> None:
    config = parse_config([], local_path=tmp_path / "absent.yaml")
    assert (config.env, config.backend, config.databricks) == ("dev", "duckdb", None)
    assert config.data_dir == Config().data_dir and config.reports_dir == Config().reports_dir
    assert config.raw_dir == config.data_dir / "raw" / DEFAULT_QUARTER


def test_local_file_sets_raw_dir(tmp_path: Path) -> None:
    local = tmp_path / "fundlens.local.yaml"
    local.write_text("envs:\n  dev:\n    raw_dir: raw_here\n")
    config = parse_config([], local_path=local)
    assert config.raw_dir == tmp_path / "raw_here"


def test_cli_raw_dir_beats_local_file(tmp_path: Path) -> None:
    local = tmp_path / "fundlens.local.yaml"
    local.write_text("envs:\n  dev:\n    raw_dir: raw_here\n")
    config = parse_config(["--raw-dir", "/elsewhere"], local_path=local)
    assert config.raw_dir == Path("/elsewhere")


def test_local_file_rejects_unknown_keys(tmp_path: Path) -> None:
    local = tmp_path / "fundlens.local.yaml"
    local.write_text("envs:\n  dev:\n    raw_dri: typo\n")
    with pytest.raises(SettingsError, match="raw_dri"):
        parse_config([], local_path=local)


def test_prod_reads_the_databricks_layout(tmp_path: Path) -> None:
    config = parse_config(["--env", "prod"], local_path=tmp_path / "absent.yaml")
    assert (config.env, config.backend) == ("prod", "databricks")
    assert config.databricks is not None and config.databricks.catalog == "fundlens"
    assert config.databricks.landing_volume == "/Volumes/fundlens/bronze/landing"
    assert config.databricks.host is None  # never in the committed file


def test_env_variables_choose_the_env_and_fill_in_the_workspace(tmp_path: Path) -> None:
    environ = {
        "FUNDLENS_ENV": "prod",
        "DATABRICKS_HOST": "https://x",
        "FUNDLENS_WAREHOUSE_ID": "w1",
    }
    env, settings = load_environment(None, REPO_SETTINGS, tmp_path / "absent.yaml", environ)
    config = config_from_settings(env, settings)
    assert config.databricks is not None
    assert (config.env, config.databricks.host, config.databricks.warehouse_id) == (
        "prod",
        "https://x",
        "w1",
    )


def test_unknown_env_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match="staging"):
        parse_config(["--env", "staging"], local_path=tmp_path / "absent.yaml")


def test_committed_settings_hold_no_workspace_details() -> None:
    prod = yaml.safe_load(REPO_SETTINGS.read_text())["envs"]["prod"]
    assert "host" not in prod and "warehouse_id" not in prod
    assert "cloud.databricks.com" not in REPO_SETTINGS.read_text()


def test_web_env_downloads_its_data(tmp_path: Path) -> None:
    config = parse_config(["--env", "web"], local_path=tmp_path / "absent.yaml")
    assert (config.backend, config.max_funds) == ("duckdb", 10)
    assert config.data_url and config.data_url.startswith("https://github.com/")
