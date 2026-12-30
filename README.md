# FundLens

*How much Nvidia do I actually own?*

An investor who holds VOO, QQQ, VUG and VTI owns four "diversified" funds. Looked through to the
companies inside them, 8.2% of the money sits in one company, NVIDIA, and 30.6% in the top five.

FundLens shows this for any portfolio of US funds and ETFs, entered by ticker, ISIN or fund name, using the holdings every fund reports
to the SEC each quarter (Form N-PORT).

**[Try the app](https://fundlens-app.streamlit.app/)**. It opens with a demo portfolio; if it is asleep, wake it with one
click.

![Exposure report for the demo portfolio](docs/images/exposure.png)

## What it answers

- **Exposure**: which companies do I own, how much, and through which fund?
- **Overlap**: how alike are my funds?
- **Data quality**: how old and how complete is the data behind each number?
- **Concentration limits, stress test, what-if**: which companies are above my limit, what does a
  price fall cost me, and what changes if I move money between funds?

## Two ways to run it

One code base and one set of SQL. Every table and result is compared between the two, to the cent.

| | Local (dev) | Cloud (prod) |
|---|---|---|
| Data engine | DuckDB | Databricks SQL |
| App | Streamlit on your computer | Streamlit, hosted |
| New quarter | two commands | scheduled GitHub Action |

### Local

Needs Python 3.11+.

1. Install:

   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -e ".[app]"
   ```

2. Download a quarter from the [SEC N-PORT page](https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets)
   and extract it to `data/raw/2026q3/`. Save the
   [SEC ticker list](https://www.sec.gov/files/company_tickers_mf.json) in `data/reference/`.

3. Load the data (about 4 minutes) and start the app:

   ```bash
   .venv/bin/fundlens ingest --quarter 2026q3
   .venv/bin/fundlens model --quarter 2026q3
   .venv/bin/streamlit run streamlit_app.py
   ```

### Cloud

Each quarter a GitHub Action downloads the SEC files and starts a Databricks job that rebuilds the
tables. The [public app](https://fundlens-app.streamlit.app/) reads a small file exported from them, so visitors
need no Databricks access. Setup, cost and limits: [docs/cloud.md](docs/cloud.md).

## How it works

SEC files → **bronze** (as delivered) → **silver** (typed and cleaned) → **gold** (one filing per
fund, one key per company) → exposure and overlap for your portfolio.

- **Companies are matched on identifiers, never on names.** Possible duplicates are listed in the
  data quality report.
- **Every rule was checked against the data first**: see the [data profile](docs/data_profile.md).
- **Every number can be traced** back to the SEC field it came from, on a page linked from each report.
- **Tests** reproduce known values from the real data, such as NVIDIA at $1,637.25.

The reasoning behind each choice is in [DECISIONS.md](DECISIONS.md).

## Limitations

US-registered funds only. Holdings are quarterly and published with a delay. Derivatives and funds
held inside other funds are not looked through.

Data: SEC, public domain. Not investment advice.
