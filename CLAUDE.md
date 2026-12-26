# FundLens ("How much Nvidia do I actually own?")

## What this is
A pet project by Martin, a data engineer with a C#/.NET background, now working in Python. It is a
portfolio piece to show CTOs, so code quality, clear data lineage and honest data-quality reporting
matter as much as the result.

The product: a private investor enters the US funds/ETFs they hold and how much they hold in each,
and gets three HTML reports:
1. **Exposure**: which companies they really own through their funds, in USD and % of portfolio.
2. **Overlap**: how similar their funds are to each other.
3. **Data quality**: as-of dates and coverage for every fund, so the numbers can be trusted.

Source data: SEC Form N-PORT quarterly data sets (public domain), https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets

The full plan, phases and acceptance criteria are in `PLAN.md`. Record decisions in `DECISIONS.md`.

## Agreed decisions (do not change without asking Martin)
- Python only. DuckDB as the engine. Runs locally. Databricks comes later, so keep SQL portable
  (standard SQL, avoid DuckDB-only tricks where a portable form exists, and note any you do use).
- User persona: private investor. US-registered funds only (N-PORT has no European UCITS funds).
- Output: three self-contained HTML files (inline CSS/JS, no CDN, open offline in a browser).
- Input: a CSV of `ticker,amount_usd`. Funds are identified by **ticker**, resolved to the SEC
  **series ID**. Fund names are never used as keys.

## Domain facts already verified on the 2026 Q3 data set
- Files are tab-separated, with a header row and no quoting. Read everything as VARCHAR first
  (`read_csv(..., delim='\t', header=true, quote='', all_varchar=true)`), then cast in the silver layer.
- Dates look like `30-JUN-2026` (`%d-%b-%Y`).
- Join keys: `ACCESSION_NUMBER` = one filing. `FUND_REPORTED_INFO` has `SERIES_ID` per filing.
  `FUND_REPORTED_HOLDING.HOLDING_ID` joins to `IDENTIFIERS.HOLDING_ID` (ISIN, ticker).
- Holdings are reported per **series**. Several tickers (share classes) share one series. Ticker to
  series mapping: `company_tickers_mf.json` from https://www.sec.gov/files/company_tickers_mf.json
  (fields: cik, seriesId, classId, symbol).
- One series can have several filings in one quarterly file (e.g. IVV has a June 2026 filing and a
  late amendment of its Sept 2025 filing). Rule: per series take the latest `REPORT_DATE`; on a tie
  an amendment (`SUB_TYPE` ending in `/A`) beats the original; then the latest `FILING_DATE`;
  then the highest `ACCESSION_NUMBER` (Martin, 2026-12-07; two series tie on everything else).
- Funds report as of different dates (mostly 30 Jun, 31 May or 31 Jul 2026 in this file). Always
  show the as-of date per fund.
- 737 filings have an empty `SERIES_ID` (not relevant funds). Exclude them.
- `PERCENTAGE` is in percent of the fund's net assets (sums to ~100.1–100.5 per fund, because of
  cash collateral). `PAYOFF_PROFILE` is `Long`, `Short` or `N/A` (derivatives).
- `ASSET_CAT`: `EC` common equity (~99.8% of these index funds), `EP` preferred, `STIV` cash
  management / securities-lending collateral vehicles, `DE` derivatives (futures, total return
  swaps; `DERIVATIVE_CAT` FUT/SWP). V1 exposure uses EC+EP Long positions only. Everything else is
  shown as separate buckets in the data quality report.
- Issuer identity: do not key on `ISSUER_NAME` (it varies between funds: "NVIDIA Corp." vs
  "NVIDIA Corp"). Key on `ISSUER_LEI` when valid (not empty, not `N/A`). Otherwise borrow the LEI via
  a CUSIP-6 crosswalk built from rows that have both, but only when the prefix has exactly one LEI
  or one LEI holds at least 90 % of its rows (Martin, 2026-12-07; a fund trust such as iShares
  `464287` shares one prefix across 48 LEIs). Placeholder CUSIPs `000000000` and `999999999` count
  as missing. Otherwise `CUSIP6:<first 6 of ISSUER_CUSIP>`,
  otherwise `NAME:<upper name>`. Several share classes (Alphabet A and C) correctly merge under one LEI.
  VTI has ~1,000 equity rows without an LEI, so the CUSIP fallback matters.

## Ways of working
- Work phase by phase from `PLAN.md`. Stop at the end of each phase, show the results, and wait
  for Martin's review before starting the next one.
- Set-based logic goes in SQL (DuckDB), orchestration and reporting in Python.
- Typed, readable Python (type hints, small functions, dataclasses where useful). Martin comes from
  C#: when you use a Python idiom that may be unfamiliar, explain it in one line.
- Tests with pytest: unit tests on tiny hand-made fixtures, plus golden tests against the reference
  values in `PLAN.md`. Run `ruff` and `pytest` before every commit.
- Small commits with clear messages, one task per commit.
- Never commit data: `data/` and `reports/` are git-ignored. No secrets, no personal data.
- If the data contradicts this file or `PLAN.md`, stop and explain rather than silently working
  around it, and log the outcome in `DECISIONS.md`.
