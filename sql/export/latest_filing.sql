-- The published data file: the filing used per fund.
select
    dataset_quarter, series_id, accession_number, series_name, cik, sub_type, report_date,
    net_assets
from gold.latest_filing
where dataset_quarter = $quarter
order by series_id
