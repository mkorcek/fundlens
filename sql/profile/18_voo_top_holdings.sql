-- title: VOO, top 10 holdings by weight
-- why: A sanity check on a fund everyone knows: the largest positions of the Vanguard S&P 500 ETF as reported.
select h.ISSUER_NAME as issuer_name, h.ISSUER_LEI as issuer_lei, h.ISSUER_CUSIP as issuer_cusip,
       h.ASSET_CAT as asset_cat, round(try_cast(h.PERCENTAGE as double), 4) as pct_of_net_assets
from ref.fund_tickers t
join bronze.FUND_REPORTED_INFO i on i.SERIES_ID = t.series_id and i.dataset_quarter = $quarter
join bronze.FUND_REPORTED_HOLDING h on h.ACCESSION_NUMBER = i.ACCESSION_NUMBER and h.dataset_quarter = $quarter
where t.ticker = 'VOO' and t.dataset_quarter = $quarter
order by try_cast(h.PERCENTAGE as double) desc
limit 10
