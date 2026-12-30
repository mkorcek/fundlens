# Decisions

Newest entries at the bottom. Each entry: date, decision, why, and what it affects.

## 1. Agreed starting decisions (2026-12-06)
Carried over from `CLAUDE.md`; change only with Martin's agreement.

- **Python + DuckDB, local only.** Databricks later, so SQL stays portable (standard SQL; any
  DuckDB-only construct is noted where used).
- **Persona: private investor; US-registered funds only.** N-PORT does not cover European UCITS funds.
- **Output: three self-contained HTML reports** (exposure, overlap, data quality), inline CSS/JS,
  no CDN, open offline.
- **Input: CSV `ticker,amount_usd`.** Tickers resolve to SEC series IDs via
  `company_tickers_mf.json`; fund names are never keys.
- **Filing choice per series:** latest `REPORT_DATE`; on a tie an amendment (`SUB_TYPE` ending `/A`)
  beats the original; then latest `FILING_DATE`. Filings with an empty `SERIES_ID` are excluded.
- **Exposure scope v1:** `ASSET_CAT` EC + EP with `PAYOFF_PROFILE = Long`. STIV, derivatives and
  other categories are reported as separate buckets.
- **Issuer key:** valid `ISSUER_LEI` → LEI borrowed via CUSIP-6 crosswalk → `CUSIP6:<6 chars>` →
  `NAME:<upper name>`. Never key on issuer name when anything better exists.
- **Raw data read as VARCHAR**, cast in the silver layer.

## 2. Tooling (2026-12-06, Phase 0)
- `uv` is not installed on this machine, so the environment is a standard `python -m venv .venv`
  with `pip install -e ".[dev]"`. Python 3.12.3. Switching to `uv` later changes nothing in
  `pyproject.toml`.
- Package uses the `src/` layout (`src/fundlens`), installed in editable mode so tests import the
  package the same way users do.
- Ruff rules: pycodestyle, pyflakes, isort, bugbear, pyupgrade, simplify; line length 100.

## 3. DuckDB pinned below 2.0 (2026-12-06, Phase 0)
- **Finding:** `duckdb` 2.0.0 and 2.0.1 crash on import with `Illegal instruction`. The development
  machine's CPU has no AVX/AVX2, and the 2.x wheels require it.
  1.5.6 (latest 1.x) works, including `strptime('30-JUN-2026', '%d-%b-%Y')`.
- **Decision:** `duckdb>=1.5,<2` in `pyproject.toml`.
- **Impact:** none on the plan; nothing needed is 2.x-only. Revisit on newer hardware, or build
  DuckDB from source if a 2.x feature is ever required. Databricks is unaffected.

## 4. Raw data stays outside the project (2026-12-06, Phase 0)
- **Decision:** the 2026q3 TSVs stay in `~/Downloads/Securities` for now (Martin). Machine-specific
  paths go in a git-ignored `fundlens.local.toml` (`[paths] raw_dir = ...`), with
  `fundlens.local.toml.example` committed as the template. `--raw-dir` on the CLI overrides it.
- **Why:** no personal paths in committed code; a fresh clone falls back to `data/raw/<quarter>/`.
  Ingest copies the five needed tables into `data/nport.duckdb`, so the TSVs are only read at load time.
- **Precedence:** CLI argument > `fundlens.local.toml` > defaults in `config.py`.
- **Superseded 2026-12-26** by `fundlens.yaml` (dev and prod environments, committed) and the
  git-ignored `fundlens.local.yaml`; see CLOUD_PLAN.md, "Agreed". The TOML file is no longer read.

## 5. Bronze layer and ingest (2026-12-07, Phase 1)
- **Bronze = the TSV as delivered.** Every column VARCHAR, column list taken from the file's own header
  (no type sniffing), `quote=''` and `escape=''` because values contain apostrophes. Empty fields
  load as NULL (DuckDB's default); the literal `N/A` stays text until silver. Lineage columns:
  `dataset_quarter`, `source_file` (file name only, no local path), `loaded_at` (UTC, one per run).
- **Idempotent per quarter:** each table is loaded in one transaction that deletes that quarter's
  rows and inserts the file. A re-run replaces the quarter; other quarters are untouched.
- **Row-count check:** loaded rows must equal the file's line count minus the header, counted on
  the raw bytes; otherwise the table's transaction rolls back and ingest fails.
- **Schema drift stops the load:** if a new file's header differs from the existing `bronze` table,
  ingest fails and names the new and missing columns. Deciding how to handle drift is left to the
  first quarter that shows it.
- **Ticker map** `ref.fund_tickers` (ticker trimmed and upper-cased, empty ticker → NULL, CIK
  zero-padded to 10) is loaded on every ingest (one snapshot per quarter since #17) when `data/reference/company_tickers_mf.json`
  exists; when it is missing, ingest still loads the quarter and says how to get the file. It is
  parsed set-based with `read_json` (row-by-row inserts took 98 s for 28,682 rows; now under 1 s).
  The 2026-12-07 download has 28,682 rows, 1 without a symbol, 12,363 series, of which 10,311 have
  a filing in 2026q3. VOO, QQQ, VUG and VTI resolve to the series IDs in PLAN.md.
- **DuckDB-specific, bronze and ref layers only:** `read_csv(...)`, `read_json(...)` with the `->>` operator, and `SET preserve_insertion_order = false`
  (lets large files stream without keeping row order, which bronze does not need).
- **Measured on this machine (2026q3, 1.23 GB):** about 53 s per full ingest, peak memory about
  1.5 GB. The database file is 552 MB after the first load and settles at about 977 MB after
  re-runs, because DuckDB reuses freed blocks instead of shrinking the file.

## 6. Profile as code (2026-12-07, Phase 2)
- **Decision:** each profiling question is one file in `sql/profile/` with a `-- title:` and a
  `-- why:` header; `fundlens profile --quarter <q>` runs them against the bronze layer and writes
  `docs/data_profile.md` with every result table and the SQL behind it. The hand-written summary
  and the rules to confirm live in `docs/data_profile_summary.md`, which the generator puts on top,
  so refreshing the numbers never overwrites the commentary.
- **Why:** every number in the profile is reproducible and traceable to a query, which is the point
  of profiling before modelling; a new quarter is profiled with one command.
- **DuckDB-specific in profiling SQL only:** `regexp_full_match`, `strptime`/`strftime`,
  `count(*) filter (...)`, `$quarter` named parameters, `group by all`. The silver and gold SQL will use
  portable forms where they exist.
- **Revised crosswalk proposal (pending Martin):** the profile showed one CUSIP-6 prefix (iShares
  Trust) carrying 48 LEIs, one per ETF, so "majority LEI wins" would mislabel holdings. The proposal
  is now "borrow only when the prefix has exactly one LEI, or one LEI holds at least 90 % of its rows;
  otherwise key on CUSIP6". See `docs/data_profile.md`, decision 2.

## 7. Medallion layer names (2026-12-07, after Phase 2)
- **Decision:** the DuckDB schemas are named `bronze` (TSVs as delivered, all VARCHAR, plus lineage),
  `silver` (typed and cleaned) and `gold` (the tables the engine reads, such as
  `gold.latest_filing` and `gold.fund_issuer_weight`), replacing `raw`, `stg` and `mart`. The
  ticker map stays in `ref`.
- **Why:** Martin asked for the medallion terms. "gold" rather than "golden", the usual term, which
  also keeps the schema apart from the golden values used in testing.
- **Unchanged:** "raw" still names the delivered TSV files on disk (`raw_dir`, `--raw-dir`,
  `data/raw/<quarter>/`), since those are files, not database tables.

## 8. Filing tie-breaker and CUSIP-6 crosswalk (2026-12-07, Martin)
- **Filing tie-breaker:** after latest report date, amendment and latest filing date, the highest
  `ACCESSION_NUMBER` wins. Two series (`S000096625`, `S000096626`) tie on everything else.
- **CUSIP-6 crosswalk:** lend an LEI only when the prefix has exactly one LEI, or one LEI holds at
  least 90 % of the prefix's equity rows; otherwise the holding keys on `CUSIP6:<prefix>`.
- **Why:** a fund trust shares one prefix across its ETFs (the iShares one has 48 LEIs), so a plain
  majority would label holdings of other ETFs with one ETF's LEI.
- **Known cost:** Baker Hughes is filed with two LEIs on the same CUSIP (58 and 9 of
  67 rows, 87 %), so VOO and VTI, which file it without an LEI, key it on the CUSIP prefix while QQQ
  uses the LEI. The two do not merge, which lowers QQQ-VOO and QQQ-VTI overlap by one shared company.

## 9. Silver and gold models (2026-12-07, Phase 3)
- **Models are SELECTs:** each model is one file `sql/<layer>/NN_<name>.sql` that becomes
  `<layer>.<name>`. `transform.py` does the create/delete/insert, so the SQL holds no DDL. Every
  model returns `dataset_quarter`; a rebuild replaces that quarter only. All models of a quarter
  build in one transaction (all or none). If a model's columns change, its table is recreated.
- **Applied from the data profile:** the placeholder series `S000000000` is treated like an empty
  `SERIES_ID`; IDENTIFIERS is pivoted to one row per holding; `PAYOFF_PROFILE` `N/A` becomes NULL
  and empty or short payoffs are not equity; derivatives are `DERIVATIVE_CAT` not null (this also
  moves warrants filed as EC out of equity).
- **Buckets:** derivative (`DERIVATIVE_CAT` set), equity (EC/EP Long), cash (STIV), other.
- **Issuer display name:** the name the funds use most often for the key, ties alphabetical.
- **Types:** percentages `decimal(18,12)`, amounts `decimal(28,12)`, so sums are exact. Casts are
  strict: a malformed number in a later quarter stops the build instead of turning into NULL.
- **Portable checks:** an LEI is valid when it has 20 characters and is not all zeros, a CUSIP when
  it has 9 characters and is not a placeholder. The profile used regexes; the result is identical
  for LEIs and adds 7 CUSIPs containing `*` or `@`, which are valid CUSIP characters.
- **DuckDB-specific:** `strptime` for dates (Databricks: `to_date(x, 'dd-MMM-yyyy')`) and `$quarter`
  parameters (Databricks: `:quarter`). Everything else is standard SQL.
- **Result on 2026q3:** 7 models in about 3 minutes (most of it `silver.holding`, 5.6 M rows);
  13,199 series chosen; all Phase 3 golden values in PLAN.md reproduce (series, accessions, holding
  rows, percentage sums, NVIDIA weights, equity issuer counts), checked by `tests/test_golden.py`.

## 10. Lineage page derived from code (2026-12-07)
- **Decision:** `fundlens lineage` writes `reports/<quarter>/lineage.html`, a self-contained page
  (inline CSS and JS, no network). The graph is derived: source files and bronze from ingest's
  table list and its real load statements, model inputs from the `schema.table` names in each SQL
  file, columns and row counts from the database. Clicking a table highlights everything up- and
  downstream and shows its columns, rows and SQL.
- **Why:** Martin asked to click through the whole line from bronze to gold; deriving it means it
  cannot drift from the code, and it can feed the Phase 6 README lineage diagram.

## 11. Engine (2026-12-07, Phase 4)
- **Set-based in SQL:** the portfolio goes into temp tables (`portfolio_position`,
  `portfolio_fund`) and the queries in `sql/engine/` do the joins and sums; `engine.py` turns the
  rows into dataclasses. Overlap and exposure are per ticker, so two share classes of one series
  each count as a fund.
- **Exact money:** USD = amount x weight x 0.01 with the amount cast to `decimal(38, 2)`. DuckDB
  turns `decimal / 100` into a float, and two `decimal(18)` operands overflow.
- **Buckets add up to the portfolio:** besides equity, cash, derivative and other, two lines close
  the total: "net other assets" (fund weights sum to about 100.1-100.5 %, the excess being cash
  collateral offset by a liability, so this line is usually slightly negative) and "not looked
  through" (tickers that are unknown or have no filing).
- **Unknown tickers and funds without a filing** do not stop the run; they become findings (error)
  and their amount sits in "not looked through".
- **Staleness reference:** "as-of older than 120 days" is measured from the latest report date in
  the quarter's data set (31 Jul 2026 for 2026q3), not from today, so a rerun months later gives
  the same warnings. PLAN.md does not name a reference date; this is my choice.
- **Golden values:** NVIDIA $1,637.25 (8.19 %) with the exact per-fund split, the top 5 to the cent,
  and all six overlap percentages within 0.1 point reproduce. Shared-company counts match for four
  pairs; QQQ-VOO is 86 (PLAN 87) and QQQ-VTI 90 (PLAN 92):
  - Baker Hughes (-1 for both pairs) is the cost of Martin's 90 % crosswalk rule (entry 8).
  - Rebuilding the prototype's rules (majority crosswalk, placeholder CUSIPs as real, regex-free
    LEI check) gives 87 and 91, and percentages equal to ours. No variant tried (all asset
    categories, any payoff, EC only, crosswalk on all rows) gives 92 together with the other five
    counts, so the last difference is taken to be a prototype artifact. `tests/test_golden.py`
    records both the PLAN values and ours.

## 12. HTML reports (2026-12-07, Phase 5)
- **`fundlens run`** prints the text summary and writes `reports/<quarter>/`: `index.html`,
  `exposure.html`, `overlap.html`, `data_quality.html` and `lineage.html`. Jinja2 templates in
  `src/fundlens/templates/` share `base.html.j2`; everything is inline (CSS, a few lines of
  vanilla JS for the company filter), so the files open offline and can be emailed.
- **Formatting only in `report.py`:** the engine's Decimals are formatted at the last step
  ($1,637.25; 8.19%); negative zero is shown as 0.
- **Autoescaping is on** for `.j2` templates (Jinja's default only covers `.html`), because issuer
  names come from filings and can contain `&` or `<`. `StrictUndefined` makes a template typo fail.
- **As-of dates on every page** (a strip under the header), plus EDGAR links per filing in the data
  quality report.
- **Data quality also lists "companies that may be split":** equity issuers keyed on CUSIP6 because
  their prefix has several LEIs (new model `gold.cusip6_conflict`). For the demo that shows
  TransDigm and Baker Hughes; the exposure filter shows Baker Hughes twice (QQQ under the LEI,
  VOO/VTI under the CUSIP prefix), which is the visible cost of the 90 % rule.

## 13. README and lineage diagram (2026-12-07, Phase 6)
- **README written for a first-time reader:** the problem first, then the reports (screenshots in
  `docs/images/`, taken with headless Chromium from the real 2026q3 run), how it works, how to run
  it, design decisions, golden-value testing, limitations and next steps.
- **The Mermaid lineage diagram is generated** by `fundlens lineage --mermaid` from the same graph
  as the lineage page, which now also includes the engine (its inputs come from `sql/engine/`).
  `tests/test_lineage.py` fails if the README's diagram drifts from the code.
- **Screenshots are committed** (about 2 MB): they show only public SEC data and the demo
  portfolio.

## 14. Column-level lineage page (2026-12-08)
- **Martin asked to click a table, then a column, and see where it comes from.** `fundlens lineage
  --columns` writes `reports/<quarter>/lineage_columns.html`, a new page next to `lineage.html`
  (which is unchanged).
- **Traced by sqlglot** (new dependency, pinned `>=30,<31` because its API moves between major
  versions) from the same model SQL that builds the tables, so it cannot drift. The schema is
  derived without the database (file headers, then each model's output), so the tracing is
  tested on header-only files; a test against the built database checks the traced columns equal
  the real ones.
- **Tags:** passed through, renamed, cast, computed (formula and every CTE hop shown), constant,
  loaded from file; plus "joined in" when the value comes from a table joined to the FROM table.
  `count(*)` columns point at the rows of the table they count. Cast is its own tag because most
  silver columns are only type conversions and "computed" would hide that.
- **ref.fund_tickers is described by hand** (four lines in `column_lineage.py`): it is filled by
  position from the JSON, so there is no SELECT to parse.
- **Which gold columns the engine reads** is found by name in `sql/engine/` (the engine also reads
  temp tables that have no schema to trace against), so it is a close guide, not a trace.
- **Layout:** the source files are folded into their bronze tables and the engine left out (both
  stay on the table page), the graph fits the window on load, scrolls to zoom and drags to pan,
  and focus mode (on by default) hides everything off the selected path and re-packs the rest.

## 15. The portfolio is shown on the exposure page (2026-12-26)
- **Martin asked to see the input portfolio in the report.** The exposure page now opens with a
  "Your portfolio" table, in the CSV's order: ticker, fund name from the SEC filing, amount, share
  of the portfolio, holdings as-of date, and whether the fund was looked through (or why not).

## 16. The Databricks backend (2026-12-27, step 4 of CLOUD_PLAN.md)
- **Same SQL, translated:** silver, gold and engine files run on Databricks after sqlglot
  translates them (`backend.py`). Only loading is written twice: bronze reads the landing volume
  with `read_files` (every column STRING, quoting off, FAILFAST), as dev uses `read_csv`.
- **Layout:** catalog `fundlens` with schemas bronze, ref, silver, gold; volumes
  `bronze.landing` (raw files per quarter), `gold.portfolios` and `gold.reports`. Free Edition
  allowed a new catalog, so the fallback names were not needed.
- **Checks:** the bronze row count must equal the file's data lines (counted in Databricks);
  `tests/test_prod_matches_dev.py` compares every table's row count and the demo portfolio's
  results, to the cent, with DuckDB.
- **Decimals:** Databricks keeps 6 decimal places where a product would need more than 38 digits,
  so exposure amounts differ from DuckDB by under $0.000002. Companies are therefore sorted by
  the amount in cents (as shown), then by key, which gives both engines the same order. This
  changed the dev order only among companies with the same amount in cents.
- **No transaction across models:** a SQL warehouse runs statements one by one, so a failed
  `model` run can leave some models rebuilt; running it again repairs that.
- **The portfolio** reaches the SQL as a temporary view over VALUES (warehouses have no temporary
  tables). Reports from `--env prod` are written to `reports/prod/<quarter>/` on this machine for
  now; the reports volume is used once the app exists.
- **Secrets:** host, warehouse id and CLI profile live only in the git-ignored
  `fundlens.local.yaml`; sign-in is the Databricks CLI's OAuth.


## 17. The ticker map keeps a snapshot per quarter (2026-12-27)
- **Martin asked whether the quarterly job keeps history.** bronze, silver and gold already do:
  each load deletes and re-inserts only its own `dataset_quarter`, so older quarters stay as they
  were. `ref.fund_tickers` did not: every load replaced the whole table with the SEC's current
  list, so an old quarter would be resolved with today's tickers.
- **Now** `ref.fund_tickers` has `dataset_quarter` too: each load stores the list as it was when
  that quarter was loaded, and `sql/engine/01_resolve.sql` uses that quarter's snapshot. A ticker
  that later moves to another fund, or disappears, still resolves for the old quarter.
- **Why snapshots, not valid-from/valid-to rows:** the list is small (about 29,000 rows per
  quarter), it changes in place without dates, and the rest of the pipeline is keyed by quarter.
- **Delta time travel** is not the history: it keeps old table versions only for days (VACUUM
  retention), so history lives in the data, by quarter, on both engines.
- An old table without the column is recreated on the next ingest (it held one undated copy).

## 18. The web app (2026-12-27, step 6)
- **Streamlit, as agreed** (CLOUD_PLAN.md section 4, option A): one file, `streamlit_app.py`,
  calling the same `look_through()` and report templates as the command line.
- **The reports open in one frame with their own menu.** They link to each other by file name,
  and inside the app there are no files, so a small script carries all pages and swaps in the
  linked one. The same HTML files are offered for download, alone or as a zip.
- **Runs in the bundle's dev target only for now:** the prod target is deployed by every quarterly
  run, which should not create or restart an app (Free Edition allows three, each stops after 24
  hours). Moving it to prod comes with a deploy-on-merge workflow.
- **Access:** only workspace users can open it. Its own service principal has USE and SELECT on
  the `fundlens` catalog (no writes) and CAN_USE on the SQL warehouse.
- **Portfolios are not stored** yet: the CSV and reports live in the browser session; saving runs
  to the portfolios and reports volumes is a later step.

## 19. App tweaks after the first try (2026-12-27)
- **A typed list** (`parse_typed_portfolio`): one fund per line, ticker then amount, split by a
  comma, semicolon, tab or spaces; "$" and thousands commas allowed. It ends in the same checks
  as a CSV file.
- **"Your portfolio" moved to the top of the Overview page**, so the first page shows what went in.
- **No Lineage tab in the reports** (Martin: the first lineage version did not fit the screen,
  and a reader of the results may not care about table structure). Instead every report's footer
  links "How these numbers are calculated" to the column lineage page, which `fundlens run` and
  the app now write next to the reports (and into the zip). In a run it is built from the
  database through the session, so it needs no raw files and works on Databricks; the app builds
  it once per quarter. `fundlens lineage` still writes both pages. Supersedes the link in #12.

## 20. Dark mode (2026-12-28)
- **The selector is Streamlit's own menu** at the top right: System, Light or Dark. The browser
  remembers the choice, and switching keeps the portfolio and the results on the page. Streamlit
  has no public way to switch the theme from a control of our own; the known workarounds change the
  theme for every user of the app or reload the page, which would lose the portfolio.
- **Both themes are in `.streamlit/config.toml`**, so "System" (the default) follows the computer.
  The menu needs `toolbarMode = "viewer"`; "minimal" hid it.
- **The reports follow the app**: a script in the frame reads the app's background colour and sets
  `data-theme` on the page. Downloaded reports have no `data-theme` and stay light, as before, and
  dark pages print as dark text on white.

## 21. What-if calculations (2026-12-28)
- **No new query for a what-if.** `whatif.py` works on the result of a run: limits compare each
  company's amount with the limit, a price change is the amount held times the change, and other
  fund amounts are applied to each fund's weights. `sql/engine/03_exposure.sql` now also returns
  those weights. A golden test checks that a scenario equals a full run.
- **Limits count from "more than"**: exactly 5 % is within a 5 % limit. All percentages are of the
  whole portfolio, funds that could not be looked through included, as on the Exposure page.
- **One company moves at a time.** A price change leaves every other company where it is.
- **No limit per country for now** (Martin): the funds looked at so far hold almost only US companies. The
  country is in silver but not in gold, so it can be added later without redoing this.

## 22. The what-if views in the app (2026-12-28)
- **A switch above the results** chooses the view: Reports (the pages as before) or a what-if view.
  Only the open view is on the page, and an input re-runs only that part (a Streamlit fragment).
  Inputs are kept while another view is open, and are gone when the browser tab closes.
  The three are called Concentration limits, Stress test and What-if, each with the question it
  answers above it.
- **The views are in `fundlens.app_views`**, not in the reports: they need inputs, and a downloaded
  report stays a fixed record of one run.
- **Limits start empty**: the user sets one, the app suggests none. Once set, the number of
  companies above it shows next to the switch in every view.
- **A scenario starts from the run's portfolio** and starts over after a new run. A fund outside the
  portfolio is looked up once, with two queries instead of a run (`look_up_fund`), and then kept
  for an hour, so trying other amounts is quick.
- **Overlap compares what two funds hold**, so other amounts never change it. The scenario says so,
  and shows overlap only for a fund that was added.
- **Streamlit stays at 1.69 for now.** It warns that `components.html`, which shows the reports, and
  `use_container_width` will be removed. The app installs its packages at every deploy, so without
  this limit a new Streamlit could break it. Moving to `st.iframe` is a follow-up.

## 23. Security scan of the app (2026-12-28)
- **Databricks' scan listed 31 warnings, all of one kind**: SQL built by joining text (f-strings).
  All were read against the deployed code (392ad5c), and none can be exploited:
  - 28 join only names, quarters and file headers that come from the code, the settings or the SEC
    files. Quarters must match `2026q3`, and identifiers and paths are quoted.
  - 1 is not SQL but an error message with the word "like" (`config.py`).
  - 1 is DuckDB only and passes the values as parameters (`backend.py`, `DuckDBSession`).
  - 1 carries what a user enters (`backend.py`, `DatabricksSession.temp_table`). `sql_literal`
    escapes it; eight hostile texts came back from the warehouse unchanged, as plain text.
- **The app's own identity can only read** the `fundlens` catalog.
- **Tickers may only have letters, digits, dots and hyphens**, now also from the table, a CSV and
  the What-if table, as in the typed list. It is a second guard in front of the escaping.

## 24. A shorter README (2026-12-29)
- **README cut from about 230 to 80 lines** (Martin): the problem, one screenshot, then a local and
  a cloud section. The local steps end in the app, which runs on DuckDB without the Databricks
  libraries. The cloud diagram, setup, cost and limits moved to `docs/cloud.md`.
- **The command line loads data and writes the reports.** Concentration limits, stress test and
  what-if are in the app only.
- **No app link yet:** the Databricks app opens for workspace members only. The link follows once
  the public hosting is chosen.

## 25. No CUSIPs in the reports or the repository (2026-12-29)
- **Why:** the SEC's data is public, but CUSIP codes belong to CUSIP Global Services, which licenses
  their use. Showing them adds nothing for an investor, so they go before the repository is public.
- **Matching is unchanged.** Companies without an LEI are still keyed on `CUSIP6:<prefix>` inside the
  database. Readers see "no LEI (CUSIP match)" instead (`IssuerExposure.public_key`), and
  "Unnamed company" where a fund filed a CUSIP as the name (`public_name`).
- **Data quality:** "Companies that may be split" no longer has a CUSIP-6 column.
- **Repository:** profile queries 11 and 18 no longer output codes, and their two tables in
  `docs/data_profile.md` were cut to match by hand. The tests use made-up codes. The data quality
  screenshot, no longer used by the README, is deleted.
- **Not done:** the Git history still holds the few codes that were committed earlier.

## 26. A public app on Streamlit Community Cloud (2026-12-30)
- **Why:** the Databricks app opens for workspace members only and stops after 24 hours. Databricks
  keeps the pipeline; the public app reads a file and needs no Databricks.
- **One file in a GitHub release.** `fundlens export` writes the newest quarter as one DuckDB file.
  A release has no 100 MB limit, unlike the repository, and replacing it leaves no old data in the
  Git history. The release has a fixed name, so the app's address for it never changes.
- **No CUSIPs in the file, since it is public.** `CUSIP6:<prefix>` becomes `CUSIP6:#<number>`,
  numbered by company name. CUSIPs and ISINs that funds typed into company names are recognised by
  their check digit and replaced. Holdings other than equity are only published as totals. The
  export reads the file back and refuses to finish if a code is left.
- **Same results.** A test compares the file with the full database: amounts, funds, buckets and
  overlaps are equal. Only companies with exactly equal amounts may be listed in another order.
- **Memory is the limit** on the free host, and most of it is Python, not DuckDB. Hence at most 10
  funds, one look-through at a time, and short-lived results of closed tabs. Measured under a cap of
  690 MB, the host's stated minimum: two visitors with the 10 broadest funds each peak at about
  640 MB, ten visitors with the demo portfolio at about 440 MB. Two with 20 such funds crashed it.

## 27. The currency is shown once (2026-12-30)
- **No "$" on every number** (Martin). Each report says "All amounts in USD" at the top, table
  headers say "(USD)", and an amount that stands alone reads "1,637.25 USD". "USD" is also clearer
  than "$", which several currencies use. A typed list may still contain "$".
- **The app's footer names the data** ("SEC N-PORT filings, 2026 Q3") instead of the environment.
  Outside the public app the environment still follows, for the developer.

## 28. A fund by ticker, ISIN or name (2026-12-30)
- **One field, and everything ends as a ticker** (`fund_input.py`). The look-through, the reports and
  the data file are unchanged, so a portfolio of tickers gives the same results as before. The
  command line still takes tickers only.
- **A ticker always wins and is certain.** One to five capitals that we do not know are treated as
  an unknown ticker, not as a name to guess from (SPY, for one, is not in the SEC's list).
- **A name is only a suggestion**, confirmed with Yes or No. The score is the share of words two
  names have in common, without words such as "fund" and "ETF". "S&P" is ignored too: the fund sold
  as "Vanguard S&P 500 ETF" files as "Vanguard 500 Index Fund". After No, the next best is offered,
  three at most. A fund with several share classes is suggested as its ETF.
- **An ISIN needs a look-up**, because the SEC data has ISINs only for what funds hold. OpenFIGI
  gives the US ticker, which is then in our list or not. A ticker counts only for an ISIN that
  starts with US: abroad, the same letters can be another fund. Tried on six US funds, all found.
  The app sends the ISIN only, and remembers the answer until it restarts.
- **A fund we do not have stays in the portfolio** as "not in FundLens yet": the rest is looked
  through, and its amount counts in the total.
- **The table shows the funds and one empty row** (Martin). While a row is being typed the number of
  rows is fixed: only then does Streamlit keep the values and the cursor when "Found as" changes. A
  finished row brings the next empty one, and a cleared row disappears.
- **The page shows the table and Run** (Martin: all options at once was messy). Pasting, uploading,
  the demo, clearing and downloading are in one window, together with the help. The quarter is only
  a choice when there is more than one. The Yes and No columns stay visible: showing them only for
  a question made Streamlit drop what was just typed.
