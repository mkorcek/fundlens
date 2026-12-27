# FundLens

*How much Nvidia do I actually own?*

FundLens looks through the US funds and ETFs in a private investor's portfolio to the companies
they really hold. It reads the SEC's public Form N-PORT data, where every US fund reports its
holdings each quarter, and writes three offline HTML reports: **exposure**, **overlap** and
**data quality**.

![Exposure report](docs/images/exposure.png)

## The problem

An investor who holds VOO, QQQ, VUG and VTI owns four "diversified" funds. Looked through, 8.2%
of the money sits in one company, NVIDIA, and the top five companies make up 30.6% of the
portfolio. VOO and VTI share 501 companies and overlap 88%. None of that is visible from the
fund names or the brokerage statement.

The data to see it is public, but it is not easy to use: 1.6 GB of tab-separated files per
quarter, several filings per fund, funds reporting as of different dates, and no shared company
identifier (the same company is "NVIDIA Corp." in one fund and "NVIDIA Corp" in another, and many
holdings carry no LEI). FundLens turns that into numbers an investor can trust, and shows how much
they can trust them.

## What you get

`fundlens run --portfolio portfolios/demo.csv` writes `reports/<quarter>/`:

| Report | Answers |
|---|---|
| **Exposure** (above) | Which companies do I own, in USD and % of my portfolio, and through which fund? Where does the rest sit (cash vehicles, derivatives)? A searchable list of every company. |
| **Overlap** | How alike are my funds? Fund-by-fund matrix and the companies behind each overlap. |
| **Data quality** | As-of date, filing (linked to SEC EDGAR), coverage and warnings per fund; companies that may appear twice. |
| **Lineage** | Every table from the SEC files to the reports, with columns, row counts and the SQL. |
| **Column lineage** | Click a table, then a column, to trace it back to the SEC file field: passed through, renamed, cast or computed (with the formula), and whether it is joined in. `fundlens lineage --columns`. |

All files are self-contained (inline CSS and JS, nothing loaded from the network) and open
offline in a browser.

| Overlap | Data quality |
|---|---|
| ![Overlap report](docs/images/overlap.png) | ![Data quality report](docs/images/data_quality.png) |

## How it works

A medallion pipeline in DuckDB, one SQL file per model, orchestrated from Python:

- **bronze**: the five N-PORT files as delivered, every column as text, plus lineage columns
  (quarter, source file, load time). A load is rejected if the row count differs from the file's
  line count or the header changed.
- **silver**: typed and cleaned. Dates parsed, amounts as exact decimals, invalid identifiers set
  to NULL, the 1 to 3 identifier rows per holding pivoted to one row.
- **gold**: what the engine reads. One filing per fund, every holding with its asset bucket and
  company key, and each fund's weight in each company.
- **engine**: resolves the portfolio's tickers to SEC fund series, then computes exposure, buckets
  and overlap in SQL and renders the reports with Jinja2.

## Run it

Python 3.11+.

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest && .venv/bin/ruff check .
```

1. Download a quarterly data set from the
   [SEC Form N-PORT data sets page](https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets)
   and extract it to `data/raw/<quarter>/`, or point `raw_dir` at the folder in
   `fundlens.local.yaml` (copy `fundlens.local.yaml.example`). Environments (`dev` on DuckDB,
   `prod` on Databricks) are defined in `fundlens.yaml`; `--env` picks one, `dev` by default.
2. Save https://www.sec.gov/files/company_tickers_mf.json from a browser as
   `data/reference/company_tickers_mf.json` (the SEC blocks scripts without a User-Agent).
3. Build and run:

```bash
.venv/bin/fundlens ingest --quarter 2026q3
```
```bash
.venv/bin/fundlens model --quarter 2026q3
```
```bash
.venv/bin/fundlens run --portfolio portfolios/demo.csv --quarter 2026q3
```

Open `reports/2026q3/index.html`. On a modest laptop ingest takes
about 50 seconds and the models about 3 minutes; `run` takes a few seconds. A portfolio is a
CSV of `ticker,amount_usd`.

### On Databricks (`--env prod`)

The same pipeline runs on a Databricks SQL warehouse (Free Edition is enough). Install the extra
libraries with `.venv/bin/pip install -e ".[dev,databricks]"`, sign in with the Databricks CLI,
and put the workspace's `host`, SQL `warehouse_id` and CLI `profile` in `fundlens.local.yaml`.
Upload the quarter's five TSVs and the ticker map to `/Volumes/fundlens/bronze/landing/<quarter>/`,
then run `ingest`, `model` and `run` with `--env prod`. The SQL files are the same; sqlglot
translates them. On Free Edition ingest takes about a minute and the models under a minute.
`FUNDLENS_TEST_PROD=1 .venv/bin/pytest` checks that every table and every number matches DuckDB.

### The web app

`streamlit_app.py` is a small web page on top of the same engine: type or upload a portfolio,
pick the quarter, press Run, read the reports and download them. Locally:
`.venv/bin/pip install -e ".[app,databricks]"`, then `.venv/bin/streamlit run streamlit_app.py`
(add `FUNDLENS_ENV=prod` to use Databricks). In the workspace it runs as a Databricks App:
`databricks bundle deploy -t dev`, then `databricks bundle run fundlens_app -t dev`.

Other commands: `fundlens info` (paths in use), `fundlens lineage` (lineage page only; `--columns` for the column-level page) and
`fundlens profile` (regenerates `docs/data_profile.md`, the data profile behind the rules).

## Design decisions

Full log with the reasoning in [DECISIONS.md](DECISIONS.md). The main ones:

- **Profile before modelling.** Every rule was checked against the data first, with one SQL file
  per question ([docs/data_profile.md](docs/data_profile.md)). That turned up rules that would
  have been wrong: derivatives span six asset codes, not one; 627,248 holdings carry a placeholder
  CUSIP; identifier rows would have double-counted weights.
- **Companies are keyed on identifiers, never names.** LEI first; a missing LEI is borrowed
  through the first six CUSIP characters only when one LEI holds at least 90% of that prefix,
  because a fund trust (iShares, prefix `464287`) shares one prefix across 48 LEIs. Otherwise the
  CUSIP prefix, and the name last. The cost is shown, not hidden: the data quality report lists
  companies that may appear twice.
- **One filing per fund, chosen by rule:** latest report date, then an amendment over the
  original, then the latest filing date, then the highest accession number.
- **Exact money.** Weights and amounts are decimals end to end; buckets add up to the portfolio
  to the cent, including a "net other assets" line for the collateral funds also owe.
- **SQL kept portable** for a later move to Databricks: models are plain SELECTs, and
  the table handling lives in Python. DuckDB-only functions are few and listed in DECISIONS.md.
- **Errors become findings.** An unknown ticker or a fund without a filing is reported, and the
  rest of the portfolio is still looked through.

## Tested against known values

About 100 tests: unit tests on small hand-made data (every number worked out by hand), and golden tests
on the real 2026q3 data. They reproduce the reference values in [PLAN.md](PLAN.md): chosen filings,
holding counts, NVIDIA at $1,637.25 (8.19%) split exactly by fund, the top five companies to the
cent, and all six overlap percentages within 0.1 point. Two shared-company counts differ by one
or two from the prototype; DECISIONS.md #11 explains why.

## Known limitations

- US-registered funds only: N-PORT has no European (UCITS) funds.
- Holdings are quarterly, published with a lag, and funds report as of different dates (shown on
  every report).
- Derivatives are a bucket, not looked through to their underlying exposure.
- No fund-of-funds look-through yet.
- Company names are shown as the funds file them, in mixed capitalisation.

## Next steps

- History across quarters: how exposure changed, and as-of alignment.
- Fund-of-funds look-through, recursively.
- UCITS ETFs through their US "twins".
- A scheduled quarterly job on Databricks, and a web app to enter a portfolio.
- A natural-language front end ("how much Apple do I own?").

## Project layout

```
sql/profile/   data profile, one question per file
sql/silver/    typed and cleaned models
sql/gold/      models the engine reads
sql/engine/    exposure, buckets and overlap for a portfolio
src/fundlens/  ingest, transform, resolve, engine, report, lineage, column_lineage, CLI
tests/         unit, fixture and golden tests
docs/          data profile and screenshots
```

Data: SEC Form N-PORT data sets and the SEC ticker map, both public domain. Not investment advice.
