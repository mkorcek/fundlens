-- The published data file: ticker to series, as of the quarter.
select ticker, series_id, dataset_quarter
from ref.fund_tickers
where dataset_quarter = $quarter
order by ticker
