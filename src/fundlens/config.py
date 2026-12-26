"""Runtime configuration: paths and the data set quarter.

Precedence (highest first): CLI arguments, the optional git-ignored ``fundlens.local.toml`` in the
project root (machine-specific paths), then the defaults below.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_REPORTS_DIR = PROJECT_ROOT / "reports"
DEFAULT_QUARTER = "2026q3"
LOCAL_CONFIG_PATH = PROJECT_ROOT / "fundlens.local.toml"

_QUARTER_PATTERN = re.compile(r"^\d{4}q[1-4]$")


def validate_quarter(quarter: str) -> str:
    """Return the quarter in canonical form (e.g. '2026q3') or raise ValueError."""
    normalised = quarter.strip().lower()
    if not _QUARTER_PATTERN.match(normalised):
        raise ValueError(f"Quarter must look like '2026q3', got {quarter!r}")
    return normalised


# frozen=True makes instances immutable, like a C# record with init-only properties.
@dataclass(frozen=True)
class Config:
    data_dir: Path = DEFAULT_DATA_DIR
    reports_dir: Path = DEFAULT_REPORTS_DIR
    quarter: str = DEFAULT_QUARTER
    # When None, raw files are expected in <data_dir>/raw/<quarter>/.
    raw_dir_override: Path | None = None

    def __post_init__(self) -> None:
        validate_quarter(self.quarter)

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


def load_local_settings(path: Path = LOCAL_CONFIG_PATH) -> dict[str, Path]:
    """Read machine-specific paths from the optional local TOML file.

    Returns an empty dict when the file does not exist. Relative paths resolve against the
    file's folder; ``~`` expands to the home directory.
    """
    if not path.exists():
        return {}
    with path.open("rb") as handle:  # tomllib needs a binary file handle
        paths = tomllib.load(handle).get("paths", {})
    known = {"data_dir", "raw_dir", "reports_dir"}
    unknown = set(paths) - known
    if unknown:
        raise ValueError(f"Unknown keys in [paths] of {path}: {sorted(unknown)}")
    return {key: (path.parent / Path(value).expanduser()) for key, value in paths.items()}
