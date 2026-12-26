from pathlib import Path

import pytest

from fundlens.cli import parse_config
from fundlens.config import DEFAULT_QUARTER, Config, validate_quarter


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


def test_cli_overrides(tmp_path: Path) -> None:
    config = parse_config(
        ["--data-dir", str(tmp_path), "--quarter", "2025Q4"],
        local_config_path=tmp_path / "absent.toml",
    )
    assert config.data_dir == tmp_path
    assert config.quarter == "2025q4"
    assert config.raw_dir == tmp_path / "raw" / "2025q4"


def test_duckdb_importable() -> None:
    import duckdb

    assert duckdb.sql("select 42").fetchone() == (42,)


def test_local_file_sets_raw_dir(tmp_path: Path) -> None:
    local = tmp_path / "fundlens.local.toml"
    local.write_text('[paths]\nraw_dir = "raw_here"\n')
    config = parse_config([], local_config_path=local)
    assert config.raw_dir == tmp_path / "raw_here"


def test_cli_raw_dir_beats_local_file(tmp_path: Path) -> None:
    local = tmp_path / "fundlens.local.toml"
    local.write_text('[paths]\nraw_dir = "raw_here"\n')
    config = parse_config(["--raw-dir", "/elsewhere"], local_config_path=local)
    assert config.raw_dir == Path("/elsewhere")


def test_missing_local_file_uses_defaults(tmp_path: Path) -> None:
    config = parse_config([], local_config_path=tmp_path / "absent.toml")
    assert config.raw_dir == config.data_dir / "raw" / DEFAULT_QUARTER


def test_local_file_rejects_unknown_keys(tmp_path: Path) -> None:
    local = tmp_path / "fundlens.local.toml"
    local.write_text('[paths]\nraw_dri = "typo"\n')
    with pytest.raises(ValueError, match="raw_dri"):
        parse_config([], local_config_path=local)
