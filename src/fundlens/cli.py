"""FundLens command line.

fundlens ingest --quarter 2026q3     load a quarter into the DuckDB bronze layer
fundlens model --quarter 2026q3      build the silver and gold layers from bronze
fundlens profile --quarter 2026q3    write docs/data_profile.md from the bronze layer
fundlens run --portfolio portfolios/demo.csv --quarter 2026q3
                                     look through a portfolio; write the HTML reports
fundlens lineage --quarter 2026q3    write reports/<quarter>/lineage.html
fundlens lineage --columns           write reports/<quarter>/lineage_columns.html (column level)
fundlens export                      write the hosted app's data file for the newest quarter
fundlens info                        show the environment and paths FundLens will use

Every command takes --env dev (DuckDB on this machine, the default) or --env prod (Databricks);
the environments are defined in fundlens.yaml.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from pathlib import Path

from fundlens import __version__
from fundlens.config import (
    DEFAULT_QUARTER,
    LOCAL_SETTINGS_PATH,
    PROJECT_ROOT,
    SETTINGS_PATH,
    Config,
    SettingsError,
    config_from_settings,
    load_environment,
    validate_quarter,
)

DEMO_PORTFOLIO = PROJECT_ROOT / "portfolios" / "demo.csv"


def _common_options() -> argparse.ArgumentParser:
    # SUPPRESS leaves an option out of the result when not given, so the same options can sit on
    # the main parser and on every subcommand without one overwriting the other.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--env", default=argparse.SUPPRESS, help="environment from fundlens.yaml (dev or prod)"
    )
    common.add_argument("--data-dir", type=Path, default=argparse.SUPPRESS)
    common.add_argument(
        "--raw-dir", type=Path, default=argparse.SUPPRESS, help="folder with the N-PORT TSVs"
    )
    common.add_argument("--quarter", type=validate_quarter, default=argparse.SUPPRESS)
    return common


def build_parser() -> argparse.ArgumentParser:
    common = _common_options()
    parser = argparse.ArgumentParser(
        prog="fundlens",
        description=__doc__,
        parents=[common],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("info", parents=[common], help="show the paths FundLens will use")
    sub.add_parser("ingest", parents=[common], help="load a quarter into the bronze layer")
    sub.add_parser("model", parents=[common], help="build the silver and gold layers")
    run = sub.add_parser(
        "run", parents=[common], help="look through a portfolio and write the reports"
    )
    run.add_argument("--portfolio", type=Path, default=DEMO_PORTFOLIO, help="ticker,amount_usd CSV")
    lineage = sub.add_parser("lineage", parents=[common], help="write a clickable lineage page")
    lineage.add_argument(
        "--mermaid", action="store_true", help="print the graph as Mermaid (for the README) instead"
    )
    lineage.add_argument(
        "--columns",
        action="store_true",
        help="write the column-level page lineage_columns.html instead of lineage.html",
    )
    export = sub.add_parser(
        "export", parents=[common], help="write the small data file that the hosted app reads"
    )
    export.add_argument("--output", type=Path, help="default: <data dir>/export/fundlens.duckdb")
    sub.add_parser("profile", parents=[common], help="write docs/data_profile.md from SQL")
    return parser


def config_from_args(
    args: argparse.Namespace,
    settings_path: Path = SETTINGS_PATH,
    local_path: Path = LOCAL_SETTINGS_PATH,
) -> Config:
    env, settings = load_environment(getattr(args, "env", None), settings_path, local_path)
    # Only the options given on the command line override the settings files.
    overrides: dict[str, Path] = {}
    if data_dir := getattr(args, "data_dir", None):
        overrides["data_dir"] = data_dir
    if raw_dir := getattr(args, "raw_dir", None):
        overrides["raw_dir_override"] = raw_dir
    return config_from_settings(
        env, settings, quarter=getattr(args, "quarter", DEFAULT_QUARTER), **overrides
    )


def parse_config(
    argv: Sequence[str] | None = None,
    settings_path: Path = SETTINGS_PATH,
    local_path: Path = LOCAL_SETTINGS_PATH,
) -> Config:
    return config_from_args(build_parser().parse_args(argv), settings_path, local_path)


def _info(config: Config) -> int:
    print(f"fundlens {__version__}: env {config.env} ({config.backend}), quarter {config.quarter}")
    if config.databricks is not None:
        d = config.databricks
        print(f"  catalog:    {d.catalog}")
        print(f"  host:       {d.host or '(not set: fundlens.local.yaml or DATABRICKS_HOST)'}")
        print(f"  warehouse:  {d.warehouse_id or '(not set: FUNDLENS_WAREHOUSE_ID)'}")
        print(f"  landing:    {d.landing_volume}")
        print(f"  portfolios: {d.portfolios_volume}")
        print(f"  reports:    {d.reports_volume}")
        return 0
    print(f"  raw files:  {config.raw_dir}")
    print(f"  ticker map: {config.ticker_map_path}")
    print(f"  database:   {config.database_path}")
    print(f"  reports:    {config.reports_dir}")
    return 0


def _ingest(config: Config) -> int:
    from fundlens.ingest import IngestError, ingest_quarter  # imported here: keeps `info` fast

    log = logging.getLogger("fundlens")
    try:
        if config.databricks is not None:
            from fundlens import databricks_pipeline
            from fundlens.backend import DatabricksBackend, backend_for

            backend = backend_for(config)
            assert isinstance(backend, DatabricksBackend)
            log.info("ingest %s from %s", config.quarter, config.databricks.landing_volume)
            result = databricks_pipeline.ingest_quarter(config, backend)
        else:
            log.info(
                "ingest %s from %s into %s", config.quarter, config.raw_dir, config.database_path
            )
            result = ingest_quarter(config)
    except IngestError as error:
        log.error("%s", error)
        return 1
    if result.ticker_rows is None:
        log.warning(
            "download https://www.sec.gov/files/company_tickers_mf.json in a browser, "
            "save it as %s and run ingest again",
            config.ticker_map_path,
        )
    log.info("done in %.1f s", result.seconds)
    return 0


def _model(config: Config) -> int:
    from fundlens.transform import TransformError, build_quarter

    log = logging.getLogger("fundlens")
    try:
        if config.databricks is not None:
            from fundlens import databricks_pipeline
            from fundlens.backend import DatabricksBackend, backend_for

            backend = backend_for(config)
            assert isinstance(backend, DatabricksBackend)
            result = databricks_pipeline.build_quarter(config, backend)
        else:
            result = build_quarter(config)
    except TransformError as error:
        log.error("%s", error)
        return 1
    log.info("built %d models in %.1f s", len(result.models), result.seconds)
    return 0


def _lineage(config: Config, as_mermaid: bool = False, columns: bool = False) -> int:
    from fundlens.column_lineage import write_column_lineage
    from fundlens.lineage import build_graph, mermaid, write_lineage

    if as_mermaid:
        print(mermaid(build_graph(config)))
        return 0

    output = write_column_lineage(config) if columns else write_lineage(config)
    logging.getLogger("fundlens").info("wrote %s", output)
    return 0


def _run(config: Config, portfolio: Path) -> int:
    from fundlens.backend import backend_for
    from fundlens.engine import look_through
    from fundlens.resolve import PortfolioError, read_portfolio
    from fundlens.summary import format_summary

    log = logging.getLogger("fundlens")
    if config.backend == "duckdb" and not config.database_path.exists():
        log.error("no database at %s: run ingest and model first", config.database_path)
        return 1
    try:
        positions = read_portfolio(portfolio)
    except (OSError, PortfolioError) as error:
        log.error("%s", error)
        return 1
    from fundlens.column_lineage import write_column_lineage
    from fundlens.report import write_reports

    out_dir = config.quarter_reports_dir
    with backend_for(config).session(read_only=True) as session:
        result = look_through(session, positions, config.quarter)
        print(format_summary(result))
        lineage = write_column_lineage(config, out_dir / "lineage_columns.html", session)
    written = write_reports(result, out_dir, lineage)
    log.info("wrote %s (open index.html)", ", ".join(p.name for p in [*written, lineage]))
    log.info("reports in %s", out_dir)
    return 0


def _export(config: Config, quarter: str | None, output: Path | None) -> int:
    from fundlens.backend import backend_for
    from fundlens.export import FILE_NAME, ExportError, write_export

    log = logging.getLogger("fundlens")
    if config.backend == "duckdb" and not config.database_path.exists():
        log.error("no database at %s: run ingest and model first", config.database_path)
        return 1
    output = output or config.data_dir / "export" / FILE_NAME
    try:
        with backend_for(config).session(read_only=True) as session:
            result = write_export(config, session, output, quarter)
    except ExportError as error:
        log.error("%s", error)
        return 1
    log.info(
        "wrote %s: %s, %s companies, %.0f MB",
        *(result.path, result.quarter, f"{result.companies:,}", result.bytes / 1e6),
    )
    return 0


def _profile(config: Config) -> int:
    from fundlens.profile import profile_quarter

    if not config.database_path.exists():
        logging.getLogger("fundlens").error(
            "no database at %s: run ingest first", config.database_path
        )
        return 1
    output = profile_quarter(config)
    logging.getLogger("fundlens").info("wrote %s", output)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")
    args = build_parser().parse_args(argv)
    log = logging.getLogger("fundlens")
    try:
        config = config_from_args(args)
    except SettingsError as error:
        log.error("%s", error)
        return 2
    if config.backend != "duckdb":
        # The Databricks libraries log every HTTP call at INFO; keep their warnings only.
        for name in ("databricks.sql", "databricks.sdk"):
            logging.getLogger(name).setLevel(logging.WARNING)
        if args.command in ("lineage", "profile"):
            log.error("%s runs on the local DuckDB database only: use --env dev", args.command)
            return 2
        d = config.databricks
        if (
            args.command in ("ingest", "model", "run", "export")
            and d
            and not (d.host and d.warehouse_id)
        ):
            log.error(
                "env %s needs host and warehouse_id: set them in fundlens.local.yaml, or "
                "DATABRICKS_HOST and FUNDLENS_WAREHOUSE_ID",
                config.env,
            )
            return 2
    if args.command == "ingest":
        return _ingest(config)
    if args.command == "model":
        return _model(config)
    if args.command == "run":
        return _run(config, args.portfolio)
    if args.command == "export":  # without --quarter: the newest one, not the default
        return _export(config, getattr(args, "quarter", None), args.output)
    if args.command == "lineage":
        return _lineage(config, args.mermaid, args.columns)
    if args.command == "profile":
        return _profile(config)
    return _info(config)
