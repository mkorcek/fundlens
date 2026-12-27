-- title: Ticker map rows with a filing this quarter
-- why: A ticker can only be looked through if its series has a filing in the quarter's data set.
with series_with_filing as (
    select distinct SERIES_ID from bronze.FUND_REPORTED_INFO where dataset_quarter = $quarter and SERIES_ID is not null
)
select
    count(*) as ticker_rows,
    count(*) filter (where t.series_id in (select SERIES_ID from series_with_filing)) as with_filing,
    round(100.0 * count(*) filter (where t.series_id in (select SERIES_ID from series_with_filing)) / count(*), 1) as pct_with_filing,
    count(distinct t.series_id) as series,
    count(distinct t.series_id) filter (where t.series_id in (select SERIES_ID from series_with_filing)) as series_with_filing
from ref.fund_tickers t
where t.dataset_quarter = $quarter
