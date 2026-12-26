-- model: one row per filing, typed: dates parsed, amounts cast, series and registrant attached.
-- The placeholder series S000000000 becomes NULL like an empty SERIES_ID (data profile rule 2).
-- DuckDB-specific: strptime (Databricks: to_date(x, 'dd-MMM-yyyy')).
select
    s.dataset_quarter,
    s.ACCESSION_NUMBER as accession_number,
    case when i.SERIES_ID = 'S000000000' then null else i.SERIES_ID end as series_id,
    i.SERIES_NAME as series_name,
    i.SERIES_LEI as series_lei,
    r.CIK as cik,
    r.REGISTRANT_NAME as registrant_name,
    s.SUB_TYPE as sub_type,
    s.SUB_TYPE like '%/A' as is_amendment,
    cast(strptime(s.REPORT_DATE, '%d-%b-%Y') as date) as report_date,
    cast(strptime(s.FILING_DATE, '%d-%b-%Y') as date) as filing_date,
    cast(strptime(s.REPORT_ENDING_PERIOD, '%d-%b-%Y') as date) as fiscal_year_end,
    cast(i.TOTAL_ASSETS as decimal(28, 12)) as total_assets,
    cast(i.NET_ASSETS as decimal(28, 12)) as net_assets
from bronze.SUBMISSION s
left join bronze.FUND_REPORTED_INFO i
    on i.ACCESSION_NUMBER = s.ACCESSION_NUMBER and i.dataset_quarter = s.dataset_quarter
left join bronze.REGISTRANT r
    on r.ACCESSION_NUMBER = s.ACCESSION_NUMBER and r.dataset_quarter = s.dataset_quarter
where s.dataset_quarter = $quarter
