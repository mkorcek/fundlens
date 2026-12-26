-- title: How the filing-choice rule resolves
-- why: Rule from CLAUDE.md: per series the latest REPORT_DATE, then an amendment beats the original, then the latest FILING_DATE. This counts the series each step decides, and the ones it cannot.
with f as (
    select i.SERIES_ID, s.ACCESSION_NUMBER,
           strptime(s.REPORT_DATE, '%d-%b-%Y') as report_date,
           strptime(s.FILING_DATE, '%d-%b-%Y') as filing_date,
           s.SUB_TYPE like '%/A' as is_amendment
    from bronze.FUND_REPORTED_INFO i
    join bronze.SUBMISSION s using (ACCESSION_NUMBER, dataset_quarter)
    where i.dataset_quarter = $quarter and i.SERIES_ID is not null
),
latest as (  -- filings on each series' latest report date
    select * from f
    where report_date = (select max(report_date) from f f2 where f2.SERIES_ID = f.SERIES_ID)
),
step2 as (   -- after "amendment beats original"
    select * from latest l
    where is_amendment = (select max(is_amendment) from latest l2 where l2.SERIES_ID = l.SERIES_ID)
),
step3 as (   -- after "latest filing date"
    select * from step2 s
    where filing_date = (select max(filing_date) from step2 s2 where s2.SERIES_ID = s.SERIES_ID)
),
per_series as (
    select f.SERIES_ID,
           count(distinct f.ACCESSION_NUMBER) as n_all,
           (select count(*) from latest l where l.SERIES_ID = f.SERIES_ID) as n_latest,
           (select count(*) from step2 s where s.SERIES_ID = f.SERIES_ID) as n_step2,
           (select count(*) from step3 s where s.SERIES_ID = f.SERIES_ID) as n_step3
    from f group by f.SERIES_ID
)
select
    case
        when n_all = 1 then '1 only one filing'
        when n_latest = 1 then '2 latest REPORT_DATE decides'
        when n_step2 = 1 then '3 amendment beats original decides'
        when n_step3 = 1 then '4 latest FILING_DATE decides'
        else '5 undecided'
    end as decided_by,
    count(*) as series
from per_series
group by decided_by
order by decided_by
