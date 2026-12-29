"""Runtime configuration: the environment (dev or prod), paths and the data set quarter.

Settings come from ``fundlens.yaml`` in the project root (committed, no secrets), which defines the
environments: ``dev`` runs locally on DuckDB, ``prod`` on Databricks. An optional git-ignored
``fundlens.local.yaml`` overrides keys per environment for one machine (for example the folder
holding the SEC files). The real Databricks host and SQL warehouse id stay out of the committed
file: put them in the local file, or in the environment variables ``DATABRICKS_HOST`` and
``FUNDLENS_WAREHOUSE_ID``.

Precedence (highest first): CLI arguments, environment variables, ``fundlens.local.yaml``,
``fundlens.yaml``, then the defaults below. The environment is chosen by ``--env``, then
``FUNDLENS_ENV``, then ``default_env`` in ``fundlens.yaml``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_REPORTS_DIR = PROJECT_ROOT / "reports"
DEFAULT_QUARTER = "2026q3"
SETTINGS_PATH = PROJECT_ROOT / "fundlens.yaml"
LOCAL_SETTINGS_PATH = PROJECT_ROOT / "fundlens.local.yaml"
BACKENDS = ("duckdb", "databricks")
PATH_KEYS = ("data_dir", "raw_dir", "reports_dir")
DATABRICKS_REQUIRED = ("catalog", "landing_volume", "portfolios_volume", "reports_volume")
DATABRICKS_KEYS = (*DATABRICKS_REQUIRED, "host", "warehouse_id", "profile")
APP_KEYS = ("data_url", "max_funds")  # the hosted app only
ENV_VARIABLES = {
    "host": "DATABRICKS_HOST",
    "warehouse_id": "FUNDLENS_WAREHOUSE_ID",
    "profile": "DATABRICKS_CONFIG_PROFILE",
}

_QUARTER_PATTERN = re.compile(r"^\d{4}q[1-4]$")


class SettingsError(ValueError):
    """fundlens.yaml or fundlens.local.yaml does not describe a usable environment."""


def validate_quarter(quarter: str) -> str:
    """Return the quarter in canonical form (e.g. '2026q3') or raise ValueError."""
    normalised = quarter.strip().lower()
    if not _QUARTER_PATTERN.match(normalised):
        raise ValueError(f"Quarter must look like '2026q3', got {quarter!r}")
    return normalised


@dataclass(frozen=True)
class DatabricksSettings:
    """Where FundLens lives in Databricks (prod). host and warehouse_id never sit in git."""

    catalog: str
    landing_volume: str
    portfolios_volume: str
    reports_volume: str
    host: str | None = None
    warehouse_id: str | None = None
    profile: str | None = None  # Databricks CLI profile used to sign in


# frozen=True makes instances immutable, like a C# record with init-only properties.
@dataclass(frozen=True)
class Config:
    data_dir: Path = DEFAULT_DATA_DIR
    reports_dir: Path = DEFAULT_REPORTS_DIR
    quarter: str = DEFAULT_QUARTER
    # When None, raw files are expected in <data_dir>/raw/<quarter>/.
    raw_dir_override: Path | None = None
    env: str = "dev"
    backend: str = "duckdb"
    databricks: DatabricksSettings | None = None
    data_url: str | None = None  # the app downloads its DuckDB file from here (fundlens.export)
    max_funds: int | None = None  # most funds per portfolio in the app; None: no limit

    def __post_init__(self) -> None:
        validate_quarter(self.quarter)
        if self.backend not in BACKENDS:
            raise SettingsError(f"backend must be one of {BACKENDS}, got {self.backend!r}")
        if self.backend == "databricks" and self.databricks is None:
            raise SettingsError(f"env {self.env!r} uses Databricks but has no catalog settings")

    @property
    def raw_dir(self) -> Path:
        """Folder with the extracted N-PORT TSV files for this quarter."""
        if self.raw_dir_override is not None:
            return self.raw_dir_override
        return self.data_dir / "raw" / self.quarter

    @property
    def reference_dir(self) -> Path:
        return self.data_dir / "reference"

    @property
    def ticker_map_path(self) -> Path:
        return self.reference_dir / "company_tickers_mf.json"

    @property
    def database_path(self) -> Path:
        return self.data_dir / "nport.duckdb"

    @property
    def quarter_reports_dir(self) -> Path:
        return self.reports_dir / self.quarter


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as handle:
        content = yaml.safe_load(handle) or {}  # safe_load builds plain dicts and lists only
    if not isinstance(content, dict):
        raise SettingsError(f"{path.name}: expected a mapping at the top level")
    return content


def load_environment(
    env: str | None = None,
    settings_path: Path = SETTINGS_PATH,
    local_path: Path = LOCAL_SETTINGS_PATH,
    environ: Mapping[str, str] = os.environ,
) -> tuple[str, dict[str, Any]]:
    """The chosen environment's name and its merged settings (local file over committed file).

    Relative paths resolve against the folder of the file that sets them; ``~`` expands to the
    home directory. Unknown keys are an error, so a typo does not silently fall back to a default.
    """
    committed, local = _read_yaml(settings_path), _read_yaml(local_path)
    name = env or environ.get("FUNDLENS_ENV") or committed.get("default_env") or "dev"
    envs = committed.get("envs") or {}
    if name not in envs:
        raise SettingsError(f"env {name!r} is not defined in {settings_path.name}: {sorted(envs)}")
    local_envs = local.get("envs") or {}
    merged: dict[str, Any] = {}
    for source, path in ((envs[name], settings_path), (local_envs.get(name), local_path)):
        for key, value in (source or {}).items():
            if key not in ("backend", *PATH_KEYS, *DATABRICKS_KEYS, *APP_KEYS):
                raise SettingsError(f"{path.name}: unknown key {key!r} in env {name!r}")
            merged[key] = path.parent / Path(value).expanduser() if key in PATH_KEYS else value
    for key, variable in ENV_VARIABLES.items():
        if environ.get(variable):
            merged[key] = environ[variable]
    return name, merged


def config_from_settings(
    env: str, settings: Mapping[str, Any], quarter: str = DEFAULT_QUARTER, **overrides: Any
) -> Config:
    """Build a Config from load_environment's result; overrides (CLI arguments) win."""
    fields: dict[str, Any] = {k: settings[k] for k in ("data_dir", "reports_dir") if k in settings}
    if "raw_dir" in settings:
        fields["raw_dir_override"] = settings["raw_dir"]
    fields.update({k: settings[k] for k in APP_KEYS if k in settings})
    backend = settings.get("backend", "duckdb")
    databricks = None
    if backend == "databricks":
        missing = [k for k in DATABRICKS_REQUIRED if k not in settings]
        if missing:
            raise SettingsError(f"env {env!r} needs {missing}")
        databricks = DatabricksSettings(
            **{k: settings[k] for k in DATABRICKS_KEYS if k in settings}
        )
    fields.update(overrides)  # dict.update: CLI arguments replace what the files said
    return Config(**fields, quarter=quarter, env=env, backend=backend, databricks=databricks)
