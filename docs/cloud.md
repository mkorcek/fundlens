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
  user(("Investor"))
  sec --> action --> landing --> job --> tables
  tables -- "SQL warehouse" --> app
  user --> app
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

## Cost and limits

- **Cost.** Free Edition and the GitHub free tier cover it: about five Action minutes a quarter
  and a small serverless warehouse that stops when idle.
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

## Run against Databricks from a laptop

`ingest`, `model` and `run` take `--env prod`. `ingest` expects the quarter's five TSVs and the
ticker map in `/Volumes/fundlens/bronze/landing/<quarter>/`. The app does the same with
`FUNDLENS_ENV=prod .venv/bin/streamlit run streamlit_app.py`.

`FUNDLENS_TEST_PROD=1 .venv/bin/pytest` checks that every table and the demo results match DuckDB,
to the cent.
