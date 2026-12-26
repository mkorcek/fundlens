-- title: Series the rule cannot decide
-- why: Filings still tied after all three steps. They need a final tie-breaker (proposed: highest ACCESSION_NUMBER), which is Martin's decision.
with f as (
    select i.SERIES_ID, i.SERIES_NAME, s.ACCESSION_NUMBER, s.SUB_TYPE, s.REPORT_DATE, s.FILING_DATE,
           strptime(s.REPORT_DATE, '%d-%b-%Y') as report_date,
           strptime(s.FILING_DATE, '%d-%b-%Y') as filing_date,
           s.SUB_TYPE like '%/A' as is_amendment
    from bronze.FUND_REPORTED_INFO i
    join bronze.SUBMISSION s using (ACCESSION_NUMBER, dataset_quarter)
    where i.dataset_quarter = $quarter and i.SERIES_ID is not null
),
ranked as (
    select *, rank() over (partition by SERIES_ID
                           order by report_date desc, is_amendment desc, filing_date desc) as rk
    from f
)
select SERIES_ID, SERIES_NAME, ACCESSION_NUMBER, SUB_TYPE, REPORT_DATE, FILING_DATE
from ranked r
where rk = 1 and (select count(*) from ranked r2 where r2.SERIES_ID = r.SERIES_ID and r2.rk = 1) > 1
order by SERIES_ID, ACCESSION_NUMBER
