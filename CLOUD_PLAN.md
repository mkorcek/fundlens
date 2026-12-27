# Plan: FundLens in the cloud (GitHub + Databricks)

Status: **agreed with Martin on 2026-12-26** (see "Agreed" below), first drafted 2026-12-15. PLAN.md
(phases 0–6, local DuckDB) is done; this plan adds phases 7–12. Phase 7 (GitHub) is done, and the
work now runs as numbered steps, each its own pull request:

1. CI: ruff and pytest on every pull request.
2. A "Your portfolio" table at the top of the exposure page.
3. `fundlens.yaml` with `dev` and `prod`, and the backend switch (local results unchanged).
4. Databricks: catalog and volumes, the Databricks backend, 2026q3 loaded and the golden values
   matched. Done 2026-12-27 (DECISIONS.md #16).

5. The quarterly job (phase 10): a GitHub Action downloads the quarter from the SEC into the
   landing volume (a GitHub runner may download, checked 2026-12-27), deploys the bundle and runs
   the Databricks Job `fundlens-quarterly`, which builds bronze, silver and gold. GitHub signs in
   as the service principal `fundlens-github`, which has rights on the `fundlens` catalog only.

6. The web app (phase 11): `streamlit_app.py`, a Databricks App in the bundle's dev target
   (portfolio editor, CSV upload, quarter, Run, the reports with their own menu, downloads). Its
   own service principal may read the `fundlens` catalog and use the SQL warehouse.

7. The write-up (phase 12): README section "In the cloud" with a diagram, cost and Free
   Edition limits.

## Agreed (2026-12-26)
- **One set of SQL files**, written for DuckDB and translated by sqlglot for Databricks
  (`src/fundlens/backend.py`; a test translates every pipeline file).
- **Settings:** `fundlens.yaml` (committed, no secrets, no workspace address) with `dev` and
  `prod`; the git-ignored `fundlens.local.yaml` holds this machine's values, including the
  Databricks host and SQL warehouse id. Sign-in comes from the Databricks CLI profile.
- **Workspace:** Databricks Free Edition.
- **Portfolio UI:** a Databricks App written in Streamlit (option A in section 4).
- **Layout in Databricks:**
  ```
  fundlens                       catalog
  ├── bronze     tables (the SEC files as delivered) + volume landing/<quarter>/ (the raw files)
  ├── ref        fund_tickers
  ├── silver     filing, holding, cusip6_crosswalk
  └── gold       tables (latest_filing, fund_holding, issuer, fund_issuer_weight, ...)
                 + volumes portfolios/ (from the app) and reports/ (one folder per run)
  ```
  The raw files do live in Databricks, in the landing volume, so bronze can be rebuilt without
  downloading again. If Free Edition cannot create a catalog, the fallback is the workspace's own
  catalog with schemas `fundlens_bronze`, `fundlens_ref`, `fundlens_silver`, `fundlens_gold`.
- **Code** lives in GitHub; deployments copy it to the workspace, so it is never edited there.
- **Still to confirm:** the data landing. Recommended: a GitHub Action downloads the quarter from
  the SEC and uploads it to the landing volume, then starts the Databricks job.

## Goal
FundLens runs without Martin's computer:
- the code lives in a GitHub repository, tested on every push;
- the data (bronze, ref, silver, gold) lives in Databricks Unity Catalog;
- a quarterly job loads a new N-PORT data set and rebuilds silver and gold;
- an investor opens a web page, enters their funds and amounts, and gets the same HTML reports as
  today (exposure, overlap, data quality, lineage).

The local version stays as it is (DEV). Same Python package, same SQL models, same reports; only
the database underneath changes.

## Target picture
```
GitHub repo ──(GitHub Actions: ruff, pytest, bundle validate/deploy)──► Databricks workspace
                                                                          │
SEC N-PORT zip ──(GitHub Action, quarterly)──► UC volume fundlens.bronze.landing/<quarter>/
                                                                          │
                       Job "fundlens-quarterly" (serverless): ingest → model → golden checks
                                                                          │
                           catalog fundlens: bronze.*  ref.*  silver.*  gold.*
                                                                          │
           Databricks App "fundlens" (Streamlit): portfolio in → engine on SQL warehouse
                                                                          │
                     HTML reports shown in the app and saved to fundlens.gold.reports volume
```

## 1. Settings file: DEV and PROD (Martin's point 1)
One committed file, `fundlens.yaml`, with no secrets in it:

```yaml
default_env: dev
envs:
  dev:
    backend: duckdb
    database: data/nport.duckdb
    raw_dir: data/raw/{quarter}          # or ~/Downloads/Securities via the local override
    reports_dir: reports
  prod:
    backend: databricks
    host: https://dbc-xxxx.cloud.databricks.com
    catalog: fundlens                    # schemas bronze, ref, silver, gold as today
    warehouse_id: <SQL warehouse id>
    landing_volume: /Volumes/fundlens/bronze/landing/{quarter}
    reports_volume: /Volumes/fundlens/gold/reports
```

- **Choosing the env:** `fundlens --env prod run ...`, or `FUNDLENS_ENV=prod`; default `dev`. The
  Databricks job and app set `FUNDLENS_ENV=prod`, so nobody types it there.
- **Machine-specific paths** (today `fundlens.local.toml`) become an optional git-ignored
  `fundlens.local.yaml` that overrides keys of an env. **[decide]** one YAML pair instead of TOML,
  as Martin suggested; adds `pyyaml` as a dependency.
- **No secrets in the file.** Authentication uses Databricks' standard chain: the CLI profile on
  Martin's laptop, the app's own service principal inside the app, and a GitHub secret (or OIDC
  federation, see section 6) in CI.

### How the code switches backend
A small `Backend` interface in `src/fundlens/backend.py`, with two implementations:

| | DEV: `DuckDBBackend` | PROD: `DatabricksBackend` |
|---|---|---|
| Connection | `duckdb.connect(path)` | `databricks-sql-connector` to the SQL warehouse |
| Table names | `silver.holding` | `fundlens.silver.holding` (catalog prefix) |
| Parameters | `$quarter` | `:quarter` |
| Load bronze | `read_csv(...)` from a local folder | `read_files(...)` from the landing volume |
| Ticker map | `read_json` + `->>` | `read_files(format => 'json')` + `from_json` |
| Portfolio input | temp tables | inline `VALUES` CTE (or a per-run table, see below) |

Everything above the backend (transform, resolve, engine, report, lineage) stays unchanged: it
already only sends SQL text and reads rows back. That was the point of keeping SQL in files.

### Keeping one set of SQL files
The models stay written in DuckDB SQL, and in PROD **sqlglot** (already a dependency, for column
lineage) translates each file to the Databricks dialect at run time. Only a few constructs differ,
and they are all known (they are the ones marked "DuckDB-specific" today):

| Today (DuckDB) | Databricks | Where |
|---|---|---|
| `strptime(x, '%d-%b-%Y')` | `to_date(x, 'dd-MMM-yyyy')` | silver.filing, profile queries |
| `read_csv`, `read_json`, `->>` | `read_files`, `from_json` | ingest only (written per backend, not translated) |
| `$quarter` | `:quarter` | every model |
| `sum(bigint)` gives HUGEINT | gives BIGINT | crosswalk `prefix_rows` (harmless) |
| decimal arithmetic rules | different precision rules | engine USD sums: **must re-check to the cent** |
| `SET preserve_insertion_order` | not needed | ingest |

A test translates every model and engine file with sqlglot and fails if a construct has no
Databricks form. If a file ever can't be translated cleanly, it gets a hand-written
`sql/<layer>/databricks/NN_name.sql` override; I expect none or one (`01_filing.sql`).

## 2. Getting the N-PORT data into Databricks (bronze, ref)
The quarterly zip is about 1.6 GB of TSVs; the holdings file alone is ~0.9 GB.

- **Landing:** a UC volume `fundlens.bronze.landing`, one folder per quarter, holding the five TSVs
  FundLens reads plus `company_tickers_mf.json`.
- **How files get there.** Two options:
  1. **GitHub Action "land-quarter"** (manual button, or scheduled when the SEC publishes):
     downloads the zip from sec.gov with a proper User-Agent, unzips, uploads the five files with
     `databricks fs cp`, then starts the Databricks job. Runs without Martin's computer.
     *Recommended.*
  2. Martin uploads them once a quarter from his laptop (`databricks fs cp` or the UI). Simplest,
     but needs his computer.

  Downloading from inside Databricks is not an option on Free Edition: its outbound internet
  access is limited to a set of trusted domains, and sec.gov is unlikely to be one.
- **Bronze load in Databricks:** `insert into fundlens.bronze.FUND_REPORTED_HOLDING select *,
  :quarter, :file, current_timestamp() from read_files('/Volumes/.../FUND_REPORTED_HOLDING.tsv',
  format => 'csv', sep => '\t', header => true, inferSchema => false, quote => '\u0000')`. Same
  rules as today: everything as STRING, delete the quarter first, and the row count must equal the
  file's line count (counted in Python from the volume file) or the load is rolled back.
- **Tables are Delta tables**, created by the same code that creates the DuckDB ones. Silver and
  gold keep the delete-quarter-then-insert pattern, which works the same on Delta.

## 3. Where things run
| Work | Runs as | Why |
|---|---|---|
| Quarterly ingest + model + golden checks | Databricks **Job** `fundlens-quarterly`, serverless Python task (the `fundlens` wheel) that sends SQL to the warehouse | Long-ish (minutes), runs a few times a year, needs no UI |
| Look-through for one portfolio | Inside the **App**, on the SQL warehouse | Takes seconds on gold (one quarter of `fund_issuer_weight` is 2.8M rows), so no job round-trip |
| Reports | Rendered by the same Jinja code; shown in the app and saved as HTML files to `fundlens.gold.reports/<run id>/` | Output stays the self-contained HTML Martin wants (point 3) |

The golden values (NVIDIA $1,637.25, the top 5 to the cent, overlap %) become a job task that
fails the run if Databricks and DuckDB disagree. That is the proof that PROD equals DEV.

## 4. How a user gives a portfolio (Martin's point 2)
| Option | How it works | For | Against |
|---|---|---|---|
| **A. Databricks App (Streamlit)** | Web page behind Databricks sign-in: upload a `ticker,amount_usd` CSV *or* type rows into an editable table (tickers checked against `ref.fund_tickers` as you type), press Run, see the report in the page, download the HTML | Real UI, no extra hosting, sign-in and access control come free, data never leaves Databricks | Viewers need a workspace account; on Free Edition an app stops after 24 hours and must be restarted (max 3 apps) |
| B. CSV in a volume + job | Drop a CSV in `fundlens.gold.portfolios/`, a job (file-arrival trigger or schedule) writes the report next to it | Very little code; same engine as today | No real UI; reports are files to download |
| C. CSV in the GitHub repo | Edit `portfolios/*.csv`, a GitHub Action runs the job | Versioned | Portfolio is visible to anyone who can see the repo |
| D. Static website | — | — | Not possible: the look-through needs the database |

**Recommendation: A, built on top of B.** The app writes the portfolio CSV to the volume and calls
the same `look_through()` as the CLI, so the CLI, the job and the app all share one code path, and
B keeps working for scripted use. Streamlit keeps it in Python (the app could later move to
Databricks' TypeScript AppKit if it needs to look more polished). **[decide]**

The app screen, in short: (1) portfolio editor with "upload CSV" and "use the demo"; (2) quarter
picker, defaulting to the latest built quarter; (3) Run; (4) the four reports in tabs, each with a
Download button; (5) a list of earlier runs read from the reports volume.

## 5. GitHub repository
- **Repository:** `fundlens` on GitHub, created private and made public once reviewed (it is a
  portfolio piece for CTOs). Commits use the GitHub noreply address, never a personal email.
- **History:** the local development history is published as one clean first commit; new work
  after that goes through feature branches and pull requests.
- **Pre-push check:** nothing under `data/`, `reports/`, `scratch/`, no `fundlens.local.*`, no
  tokens; the screenshots in `docs/images/` hold only public SEC data and the demo portfolio.
- **CI (GitHub Actions):** on every push and PR, ruff + pytest on DuckDB (the tests need no data;
  the golden tests skip without the database) + `databricks bundle validate`. On merge to `main`,
  `databricks bundle deploy -t prod`.

## 6. Deploying to Databricks: Asset Bundle
One `databricks.yml` at the repo root describes everything Databricks runs:
- `artifacts`: the `fundlens` wheel built from `pyproject.toml`;
- `resources.jobs.fundlens_quarterly`: tasks `ingest` → `model` → `golden_checks`, serverless;
- `resources.apps.fundlens`: the Streamlit app, with the SQL warehouse and the two volumes granted as
  app resources;
- `targets`: `dev` (Martin's own copy in the workspace, resources prefixed with his name, for trying
  changes) and `prod`.

The catalog, schemas and volumes are created once by a setup step in the bundle (SQL `create ...
if not exists`), so a fresh workspace can be rebuilt from the repo.

### Secrets and sign-in
| Who | How it signs in | Stored where |
|---|---|---|
| Martin's laptop | existing CLI profile (OAuth) | `~/.databrickscfg`, never in the repo |
| GitHub Actions | a Databricks service principal: OIDC federation if the workspace allows it (no stored secret), else an OAuth secret or token | GitHub repository secrets |
| The App | its own service principal, created by Databricks | nothing to store |
| The Job | runs as Martin or the service principal | nothing to store |

## 7. Phases
Each phase ends with a review, as before.

**Phase 7: GitHub.** Clean first commit, pre-push check, first push (only after Martin's
go-ahead), then a CI workflow (ruff + pytest) added through a pull request. *Done when:* CI is
green on GitHub.

**Phase 8: settings and backend switch, still local.** `fundlens.yaml` + `--env`; `Backend`
interface; `DuckDBBackend` holds today's behaviour; sqlglot translation test for every SQL file.
*Done when:* all tests pass, DEV reports are byte-identical to today's, and every model translates
to Databricks SQL.

**Phase 9: PROD data on Databricks.** Catalog, schemas, volumes; `DatabricksBackend`; land 2026q3
(upload once by hand for this phase); ingest, model, golden checks run from the laptop with
`--env prod`. *Done when:* bronze row counts equal the file line counts and every golden value
matches DuckDB to the cent.

**Phase 10: Job, bundle, CI deploy.** `databricks.yml`; job `fundlens-quarterly`; GitHub Action
"land-quarter"; deploy on merge to `main`. *Done when:* a new quarter can be loaded with one click in
GitHub and nothing runs on the laptop.

**Phase 11: the app.** Streamlit app: portfolio editor and upload, ticker check, run, reports in
tabs, download, earlier runs. *Done when:* the demo portfolio gives the same reports in the app as
`fundlens run` locally.

**Phase 12: write-up.** README section on the cloud version with a diagram, cost and Free Edition
limits, DECISIONS entries, and the CLAUDE.md "Agreed decisions" updated (today they say "runs
locally" and "input is a CSV").

## 8. What Martin does himself
1. Keep the GitHub account's email private and 2FA on.
2. Confirm which Databricks workspace to use; I'll only use a CLI profile after Martin confirms
   it is the one.
3. In that workspace: allow creating the `fundlens` catalog (or tell me which existing catalog to
   use), and create the service principal for GitHub Actions (I'll write the exact steps).
4. Add the GitHub secrets (host, service principal ID and secret), since I don't handle
   credentials.
5. Approve each first: first push, first deploy, first PROD data load.

## 9. Risks and limits
- **Free Edition** (if that is the workspace): serverless only, one SQL warehouse (2X-Small), up to
  3 apps that stop after 24 hours, 5 concurrent job tasks, limited outbound internet, no commercial
  use, and inactive accounts may be deleted. All fine for a portfolio piece; the 24-hour app stop
  is the visible one (restart from the UI, or a small scheduled job restarts it).
- **Decimal precision** differs between engines; the golden checks are there to catch it.
- **Cost** on a paid workspace: the warehouse auto-stops; a quarterly load plus occasional app use
  should be a few dollars a month. To be measured in phase 9.
- **Who can see the app:** only users of the workspace. Sharing it with a CTO means adding them as
  a workspace user, or sending the downloaded HTML (which needs no server).

## 10. Decisions as first proposed (2026-12-15; outcomes in "Agreed" above)
1. **Portfolio UI:** Databricks App with Streamlit (A, recommended), or volume + job only (B)?
2. **Settings format:** move to `fundlens.yaml` + git-ignored `fundlens.local.yaml` (recommended,
   your point 1), or keep TOML?
3. **SQL for Databricks:** translate the DuckDB SQL with sqlglot at run time (recommended, one set of
   files), or keep a second hand-written set?
4. **Data landing:** GitHub Action downloads from the SEC and uploads (recommended, no laptop
   needed), or you upload each quarter yourself?
5. **Workspace:** which one, and is it Free Edition or paid?
