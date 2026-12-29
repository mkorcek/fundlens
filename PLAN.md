# Plan: FundLens, phase 1 (local, DuckDB)

## Goal
`python -m fundlens run --portfolio portfolios/demo.csv --quarter 2026q3` produces three HTML
reports in `reports/2026q3/`: `exposure.html`, `overlap.html`, `data_quality.html` (plus a small
`index.html` linking them).

## Inputs
| Input | Where | Notes |
|---|---|---|
| N-PORT quarterly data set (extracted TSVs) | `data/raw/2026q3/` | Martin copies the files from `~/Downloads/Securities` (or symlinks the folder). ~1.6 GB in total; the holdings file is ~950 MB. |
| Fund ticker map | `data/reference/company_tickers_mf.json` | Martin downloads it in a browser from https://www.sec.gov/files/company_tickers_mf.json (the SEC blocks scripts without a User-Agent; if you add a downloader, send a descriptive User-Agent). |
| Portfolio | `portfolios/demo.csv` | `ticker,amount_usd`. Demo: VOO 10000, QQQ 5000, VUG 3000, VTI 2000. |

## Outputs
1. **exposure.html**
   - Header: portfolio total, number of funds, data set quarter, holdings as-of dates per fund.
   - Summary buckets: equities, cash/money-market vehicles (STIV), derivatives, other or unidentified.
   - Top 25 companies: rank, company, USD exposure, % of portfolio, contribution by fund
     (stacked bar made of inline divs is fine).
   - Full table of all companies with a simple client-side text filter (vanilla JS).
2. **overlap.html**
   - Fund × fund matrix of overlap %, shaded by value, and the number of shared companies.
   - Overlap(A, B) = sum over issuers of min(weight in A, weight in B), using equity weights in % of
     net assets.
   - For each pair, the top 5 shared companies.
3. **data_quality.html**
   - Per fund: ticker, series ID, fund name, report (as-of) date, filing type, accession number with a
     link to the EDGAR filing (`https://www.sec.gov/Archives/edgar/data/<CIK>/<accession without dashes>/`,
     CIK from `REGISTRANT`), net assets, holding rows, sum of percentages, % equity / STIV /
     derivatives, issuers keyed by LEI vs CUSIP-6 vs name.
   - Warnings: ticker not found, fund has no filing in this data set, as-of date older than 120 days,
     percentage sum outside 98–102.

All three are self-contained HTML (inline CSS/JS, no external resources), rendered with Jinja2.

## Repository layout
```
fundlens/
  CLAUDE.md  PLAN.md  DECISIONS.md  README.md  pyproject.toml  .gitignore
  data/raw/<quarter>/        # git-ignored
  data/reference/            # git-ignored
  data/nport.duckdb          # git-ignored
  portfolios/demo.csv
  sql/                       # bronze -> silver -> gold transformations, one file per model
  src/fundlens/
    config.py  ingest.py  transform.py  resolve.py  engine.py  report.py  cli.py
    templates/  (exposure.html.j2, overlap.html.j2, data_quality.html.j2, base.html.j2)
  tests/  (fixtures/, test_*.py)
  reports/                   # git-ignored
```
Stack: Python 3.11+, duckdb, jinja2, pytest, ruff. Environment managed with `uv` (or venv + pip if
`uv` is not installed). CLI with `argparse`, so no extra dependency.

## Data layers in DuckDB (`data/nport.duckdb`)
- `bronze.*`: the five N-PORT tables as-is (all VARCHAR) plus `dataset_quarter`, `source_file`,
  `loaded_at`. Tables: SUBMISSION, REGISTRANT, FUND_REPORTED_INFO, FUND_REPORTED_HOLDING, IDENTIFIERS.
- `ref.fund_tickers`: ticker, class_id, series_id, cik from `company_tickers_mf.json`.
- `silver.filing`: one row per filing, typed (dates, amounts), with series and registrant.
- `silver.holding`: one row per holding, typed and cleaned (invalid LEI/CUSIP and `N/A` to NULL),
  with ISIN and ticker pivoted from IDENTIFIERS.
- `silver.cusip6_crosswalk`: per CUSIP-6 prefix, the LEI it lends (NULL when ambiguous).
- `gold.latest_filing`: one chosen filing per series and quarter (rule in CLAUDE.md).
- `gold.fund_holding`: every holding of the chosen filings with its asset bucket (equity, cash,
  derivative, other) and issuer key.
- `gold.issuer`: one row per issuer key with a display name.
- `gold.fund_issuer_weight`: series, quarter, as-of date, issuer_key, issuer display name, asset
  bucket, weight %.
- The engine reads only `gold.*` and the portfolio. Models are SELECTs in `sql/<layer>/NN_<name>.sql`;
  `fundlens model --quarter <q>` builds them in order.

## Phases (stop for Martin's review after each)

### Phase 0: Setup
- `git init`, `pyproject.toml`, `.gitignore` (data/, reports/, .venv/), `ruff` config, empty package,
  `pytest` running, `DECISIONS.md` with the decisions from CLAUDE.md as entry 1.
- Config: data folder and quarter from CLI arguments, with defaults in `config.py`.
- **Done when:** `pytest` and `ruff check` pass on an empty project, and the first commit is made.

### Phase 1: Ingest a quarter
- `fundlens ingest --quarter 2026q3` loads the five tables into `bronze.*` and the ticker map into
  `ref.fund_tickers`. Re-running for the same quarter replaces that quarter only (idempotent).
- Log row counts and duration per table.
- **Done when:** row counts equal line counts minus the header (SUBMISSION has 14,066 rows), a re-run
  gives the same counts, and the full ingest takes a few minutes at most.

### Phase 2: Profile before modelling
- Write `docs/data_profile.md` from SQL queries: filings per series, report-date distribution,
  ASSET_CAT / PAYOFF_PROFILE / DERIVATIVE_CAT mix, LEI and CUSIP coverage, percentage sums per filing,
  the share of ticker-map rows that have a filing in this quarter.
- **Done when:** Martin has reviewed the profile and confirmed or adjusted the rules in CLAUDE.md.
  This is the "understand the data before building" step; it is part of the portfolio story.

### Phase 3: Model (silver and gold)
- SQL files for `silver.*`, `gold.latest_filing`, `gold.fund_issuer_weight`, including the issuer-key
  rule with the CUSIP-6 crosswalk.
- Unit tests with tiny fixtures: amendment beats original on the same report date; latest report date
  wins; blank SERIES_ID excluded; Alphabet A and C merge into one issuer; an issuer missing its LEI in
  one fund still merges through CUSIP-6; NAME fallback is used only when both LEI and CUSIP are missing.
- **Done when:** tests pass and the golden values below are reproduced from the gold tables.

### Phase 4: Engine
- `resolve.py`: tickers to series, with clear errors for unknown tickers. Results go to the data
  quality report, not only to the log.
- `engine.py`: exposure by issuer (amount × weight / 100, summed across funds), buckets, and the
  overlap matrix with shared-company lists. Return plain dataclasses or row lists, without HTML.
- **Done when:** unit tests on a hand-calculated 2-fund fixture pass, and golden tests pass.

### Phase 5: HTML reports
- Jinja2 templates as specified under Outputs, consistent styling via `base.html.j2`, numbers
  formatted ($1,637.25; 8.19%), as-of dates visible on every report.
- **Done when:** `fundlens run ...` writes all four files, they open offline in a browser, the
  numbers match the golden values, and Martin has looked at them and given feedback.

### Phase 6: README and polish
- README written for a first-time reader: the problem (why before how), a screenshot of each report, a data lineage
  diagram (Mermaid), how to run it, design decisions, known limitations (US funds only, quarterly lag
  and differing as-of dates, derivatives excluded from exposure, no fund-of-funds look-through yet),
  and next steps.
- **Done when:** a fresh clone plus the documented steps reproduces the reports.

## Golden reference values
Computed in a chat prototype from the 2026q3 data set (all four funds as of 30 Jun 2026), using
the demo portfolio and the rules above. Reproduce them within ±0.01 USD and ±0.1 percentage point.
If you can't, investigate and record in DECISIONS.md which result is right and why.

| Check | Expected |
|---|---|
| Series IDs | VOO S000002839, QQQ S000101292, VUG S000002842, VTI S000002848 |
| Chosen accessions | VOO 0000036405-26-000473, QQQ 0001067839-26-000030, VUG 0000036405-26-000474, VTI 0000036405-26-000480 |
| Holding rows | VOO 520, QQQ 105, VUG 152, VTI 3,546 |
| Sum of PERCENTAGE | VOO 100.09, QQQ 100.28, VUG 100.27, VTI 100.47 |
| NVIDIA weight | VOO 7.5142%, QQQ 7.5968%, VUG 12.6294%, VTI 6.3554% (LEI 549300S4KLFTLO7GSQ80) |
| NVIDIA exposure | $1,637.25 = 8.19% of $20,000 (VOO 751.42, QQQ 379.84, VUG 378.88, VTI 127.11) |
| Top 5 companies | NVIDIA 1,637.25; Apple 1,459.89; Alphabet 1,310.51; Microsoft 952.03; Amazon 760.79 |
| Overlap | VOO–VTI 88.1% (501 shared); QQQ–VUG 59.2% (55); VOO–VUG 57.5% (121); QQQ–VOO 54.5% (87); VTI–VUG 52.2% (145); QQQ–VTI 48.2% (92) |
| Distinct issuers (equity) | VOO 503, QQQ 101, VUG 145, VTI 3,479 |

## Out of scope for phase 1 (later)
History across quarters and as-of comparisons; fund-of-funds recursive look-through; UCITS ETFs via
US "twins"; Databricks version (Delta tables, scheduled quarterly job); a Claude skill as a
natural-language front end; any web app or user accounts.

## First message to paste into Claude Code
> Read CLAUDE.md and PLAN.md. Confirm in a few lines what you understood and list any questions.
> Then do Phase 0 only and stop for my review.
