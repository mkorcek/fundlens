-- model: the one filing used per series and quarter.
-- Rule: latest report date, then an amendment beats the original, then the latest filing date,
-- then the highest accession number (Martin, 2026-12-07; the SEC assigns them in order).
-- Filings without a series are left out.
with ranked as (
    select
        f.*,
        row_number() over (
            partition by series_id
            order by report_date desc, is_amendment desc, filing_date desc, accession_number desc
        ) as rk,
        count(*) over (partition by series_id) as filings_in_quarter
    from silver.filing f
    where dataset_quarter = $quarter and series_id is not null
)
select
    dataset_quarter, series_id, accession_number, series_name, cik, registrant_name, sub_type,
    report_date, filing_date, net_assets, filings_in_quarter
from ranked
where rk = 1
