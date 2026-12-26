-- title: Filings per series
-- why: The filing-choice rule only matters for series with more than one filing. Filings with an empty SERIES_ID are shown as their own row.
with per_series as (
    select SERIES_ID, count(*) as filings
    from bronze.FUND_REPORTED_INFO
    where dataset_quarter = $quarter and SERIES_ID is not null
    group by SERIES_ID
)
select cast(filings as varchar) as filings_per_series, count(*) as series, sum(filings) as filings
from per_series group by filings
union all
select 'empty SERIES_ID', null, count(*)
from bronze.FUND_REPORTED_INFO where dataset_quarter = $quarter and SERIES_ID is null
order by filings_per_series
