# FundLens in the cloud

The same code and SQL as on a laptop, run by GitHub Actions and Databricks. The plan behind it is
in [CLOUD_PLAN.md](../CLOUD_PLAN.md), the decisions in [DECISIONS.md](../DECISIONS.md).

```mermaid
flowchart LR
  sec["SEC N-PORT data set<br/>and ticker map"]
  laptop["Laptop<br/>DuckDB"]
  subgraph gh["GitHub"]
    action["Action, quarterly<br/>download, deploy, run"]
  end
  subgraph dbx["Databricks Free Edition"]
    landing[("Volume<br/>bronze.landing")]
    job["Job fundlens-quarterly<br/>serverless"]
    tables[("Unity Catalog fundlens<br/>bronze, ref, silver, gold")]
    app["App<br/>Streamlit"]
  end
  release[("GitHub release<br/>app-data")]
  web["Public app<br/>Streamlit Community Cloud, DuckDB"]
  user(("Investor"))
  sec --> action --> landing --> job --> tables
  tables -- "SQL warehouse" --> app
  tables -- "export, no CUSIPs" --> release --> web
  user --> web
  sec -. "same SQL" .-> laptop
```

## The parts

- **Landing.** On the 15th after each quarter ends, a GitHub Action downloads the SEC zip,
  uploads the five files and the ticker map to a Unity Catalog volume, deploys the bundle
  (`databricks.yml`) and runs the job. It signs in as a service principal with an OAuth secret;
  nothing runs on a laptop. A quarter can also be loaded by hand from the Actions tab.
- **The job** runs the same `ingest` and `model` steps as the laptop, against a SQL warehouse.
  The SQL files are written for DuckDB and translated with sqlglot, so there is one copy of the
  logic. Tables keep every quarter (`dataset_quarter`), and a rebuilt quarter replaces only its
  own rows. A full quarter takes about five minutes end to end, of which ingest and the models are
  under a minute each.
- **The app** (`streamlit_app.py`) reads gold through the warehouse. Its own service principal may
  only read the catalog, and only workspace users can open it.

- **[The public app](https://fundlens-app.streamlit.app/)** is the same `streamlit_app.py` on Streamlit Community Cloud, with
  `FUNDLENS_ENV=web`. It does not touch Databricks: after each load, `publish-data.yml` runs
  `fundlens export` and attaches one DuckDB file (about 56 MB) to the public release `app-data`.
  The app downloads it at start and looks for a newer one every 6 hours. The file holds the newest
  quarter only, and no CUSIPs or ISINs.
- **ISINs** that a visitor types are looked up at [OpenFIGI](https://www.openfigi.com/api/documentation),
  a free public service (25 requests a minute without a key). Only the ISIN is sent. If it does not
  answer, tickers and names still work.

## Cost and limits

- **Cost.** Free Edition and the GitHub free tier cover it: about five Action minutes a quarter
  and a small serverless warehouse that stops when idle.
- **Streamlit Community Cloud** is free, with
  [0.7 to 2.7 GB of memory](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app).
  The app therefore takes at most 10 funds per portfolio, runs one look-through at a time, and
  forgets a closed tab's results after 30 seconds. It sleeps after 12 hours without visitors; any
  visitor can wake it. It is hosted in the United States.
- **Free Edition limits.** One small SQL warehouse, at most three apps, and an app stops after 24
  hours (restart it under Compute, Apps). No SLA, so it is a demo, not a service. On a paid
  workspace the same bundle deploys unchanged.

## Set it up

1. Install the Databricks libraries with `.venv/bin/pip install -e ".[dev,app,databricks]"` and
   sign in with the Databricks CLI.
2. Copy `fundlens.local.yaml.example` to `fundlens.local.yaml` and fill in the workspace's `host`,
   SQL `warehouse_id` and CLI `profile`.
3. For the quarterly load, add the repository secrets listed at the top of
   [quarterly.yml](../.github/workflows/quarterly.yml).
4. Deploy and start the app:

   ```bash
   databricks bundle deploy -t dev
   databricks bundle run fundlens_app -t dev
   ```

### The public app

1. Publish the data file: in the Actions tab, run **Publish app data** once. After that it follows
   every quarterly load.
2. On [share.streamlit.io](https://share.streamlit.io), create an app from this repository, branch
   `main`, main file `streamlit_app.py`. Under **Advanced settings**, choose Python 3.12 and enter
   this under **Secrets** (it is a setting, not a secret):

   ```toml
   FUNDLENS_ENV = "web"
   ```

To try it on a laptop, run `.venv/bin/fundlens export`, serve `data/export/` with
`python3 -m http.server 8790`, set `data_url` for `web` in `fundlens.local.yaml` to
`http://127.0.0.1:8790/fundlens.duckdb`, and start the app with `FUNDLENS_ENV=web`.

## Run against Databricks from a laptop

`ingest`, `model` and `run` take `--env prod`. `ingest` expects the quarter's five TSVs and the
ticker map in `/Volumes/fundlens/bronze/landing/<quarter>/`. The app does the same with
`FUNDLENS_ENV=prod .venv/bin/streamlit run streamlit_app.py`.

`FUNDLENS_TEST_PROD=1 .venv/bin/pytest` checks that every table and the demo results match DuckDB,
to the cent.
