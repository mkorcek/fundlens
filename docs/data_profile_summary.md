## Summary

The five tables loaded for 2026q3 are complete: row counts match the files, every key is unique,
and no row points to a missing parent (see also the full raw-file profile in
`reports/profile/`). The four demo funds reproduce PLAN.md's golden values for series, filing,
holding rows and percentage sums (query 17), and VOO's top holdings look as expected, with
Alphabet's two share classes already sharing one LEI (query 18).

What the data says about the rules in `CLAUDE.md`, with the query that shows it:

| # | Rule in CLAUDE.md | What the data shows | Status |
|---|---|---|---|
| 1 | Read TSVs as VARCHAR, no quoting, dates `%d-%b-%Y` | Holds for every file and date column (Phase 1 checks; query 3) | confirmed |
| 2 | Exclude filings with an empty `SERIES_ID` | 737 filings (query 2); one more uses the placeholder `S000000000` | confirm, and add the placeholder |
| 3 | Filing choice: latest `REPORT_DATE` → amendment → latest `FILING_DATE` | Decides 13,198 of 13,200 series; latest filing date never decides; 2 series stay tied (queries 4, 5) | decided: highest `ACCESSION_NUMBER` wins |
| 4 | `PERCENTAGE` is % of net assets and sums to about 100.1–100.5 | True for the demo funds; across all filings only 9,728 of 14,057 sum to 98–102, and 1,504 of 8,007 equity funds are outside (query 14) | confirm; the 98–102 check stays a warning |
| 5 | `PAYOFF_PROFILE` is Long, Short or N/A | Also empty on 10,412 rows (query 7) | adjust: empty counts as not Long |
| 6 | Derivatives are `ASSET_CAT` DE (FUT, SWP) | Derivatives span 6 codes (DE, DFE, DIR, DCR, DCO, DO) and 7 derivative types; 19 EC rows are warrants (queries 6, 8) | adjust: derivatives = `DERIVATIVE_CAT` not null, which also takes the 19 warrants out of equity |
| 7 | Exposure = EC + EP, Long | 1,876,139 rows; 22,214 short equity rows are excluded (queries 6, 9) | confirmed |
| 8 | Issuer key: LEI → LEI via CUSIP-6 → `CUSIP6:` → `NAME:` | 81.2 % of exposure rows have an LEI, 9.9 % only a CUSIP, 8.9 % neither (query 9); 627,248 placeholder CUSIPs must count as missing (query 10) | confirm, and add placeholders as missing |
| 9 | CUSIP-6 crosswalk | 665 of 13,058 prefixes carry several LEIs; the extreme is iShares Trust (`464287`) with 48 LEIs, one per ETF (queries 11, 12). Of 186,081 CUSIP-only rows, 48,935 find exactly one LEI, 5,476 a dominant one, 5,174 only ambiguous ones, 126,496 none (query 13) | decided: the 90 % rule below |
| 10 | `HOLDING_ID` joins to `IDENTIFIERS` | 1,165,496 holdings have 2 or 3 identifier rows, never more than 1 ISIN (query 16) | adjust: pivot to one row per holding before joining |
| 11 | Tickers resolve to series via `company_tickers_mf.json` | 87.3 % of ticker rows have a filing this quarter (query 15); the rest go to the data quality report as "no filing" | confirmed |

### Decisions (Martin approved both on 2026-12-07)

1. **Filing tie-breaker (rule 3).** `S000096625` Founder-Led ETF and `S000096626` Founder-Led 2x Daily ETF
   each have two original filings with the same report and filing date. Proposed: the highest
   `ACCESSION_NUMBER` wins (the SEC assigns them in order, so it is the later submission).
2. **CUSIP-6 crosswalk (rule 9).** Yesterday's proposal was "the majority LEI wins". The iShares case
   shows why that is unsafe: a fund trust shares one CUSIP prefix across all its ETFs, and the
   majority rule would label 684 holdings of other iShares ETFs with one ETF's LEI. Revised proposal:
   borrow an LEI only when the prefix has exactly one LEI, or one LEI holds at least 90 % of the
   prefix's rows; otherwise key on `CUSIP6:`. That leaves 5,174 rows on the CUSIP6 key, and every
   prefix with several LEIs is listed in the data quality report.
