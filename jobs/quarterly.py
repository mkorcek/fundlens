"""Databricks Job entry point: load one N-PORT quarter and build silver and gold (--env prod).

Runs as a Python script task on serverless compute, from the files the bundle deploys
(databricks.yml), so fundlens.yaml and sql/ sit next to src/ exactly as in the repository.
Parameters: --quarter (e.g. 2026q3; default the last quarter that has ended) and --warehouse-id.
Sign-in needs nothing here: inside Databricks the SDK uses the job's own identity.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from pathlib import Path

# The bundle deploys the repository as files; make src/ importable without installing a wheel.
# (__file__ is not set in every Databricks runner, hence the fallback on the working directory.)
ROOT = Path(__file__).resolve().parents[1] if "__file__" in globals() else Path.cwd().parent
sys.path.insert(0, str(ROOT / "src"))


def last_ended_quarter(today: date) -> str:
    quarter = (today.month - 1) // 3  # 0 in Jan-Mar: the last ended quarter is Q4 of last year
    return f"{today.year - 1}q4" if quarter == 0 else f"{today.year}q{quarter}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quarter", default="")
    parser.add_argument("--warehouse-id", required=True)
    args = parser.parse_args(argv)
    quarter = args.quarter or last_ended_quarter(date.today())

    from databricks.sdk.core import Config as SdkConfig

    os.environ["FUNDLENS_WAREHOUSE_ID"] = args.warehouse_id
    os.environ.setdefault("DATABRICKS_HOST", SdkConfig().host)  # the workspace the job runs in

    from fundlens.cli import main as fundlens

    for command in ("ingest", "model"):
        if (code := fundlens([command, "--env", "prod", "--quarter", quarter])) != 0:
            raise SystemExit(f"fundlens {command} failed with exit code {code}")
    return 0


if __name__ == "__main__":
    main()
