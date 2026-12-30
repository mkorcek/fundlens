-- Every ticker of the quarter with its fund's name and size, to recognise what a user types.
-- A NULL name means that the fund has no filing in this quarter.
select t.ticker, t.series_id, f.series_name, f.net_assets
from ref.fund_tickers t
left join gold.latest_filing f
    on f.series_id = t.series_id and f.dataset_quarter = t.dataset_quarter
where t.dataset_quarter = $quarter and t.ticker is not null
order by t.ticker
