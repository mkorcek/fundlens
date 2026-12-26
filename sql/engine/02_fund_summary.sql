-- Per fund: holding rows, sum of PERCENTAGE, % of net assets per bucket, and how its equity issuers
-- are keyed (LEI, CUSIP-6 or name). Feeds the data quality report.
select
    p.ticker,
    sum(w.holding_rows) as holding_rows,
    sum(w.weight_pct) as percentage_sum,
    sum(case when w.asset_bucket = 'equity' then w.weight_pct else 0 end) as equity_pct,
    sum(case when w.asset_bucket = 'cash' then w.weight_pct else 0 end) as cash_pct,
    sum(case when w.asset_bucket = 'derivative' then w.weight_pct else 0 end) as derivative_pct,
    sum(case when w.asset_bucket = 'other' then w.weight_pct else 0 end) as other_pct,
    count(distinct case when w.asset_bucket = 'equity' and w.issuer_key not like '%:%'
                        then w.issuer_key end) as equity_issuers_lei,
    count(distinct case when w.asset_bucket = 'equity' and w.issuer_key like 'CUSIP6:%'
                        then w.issuer_key end) as equity_issuers_cusip6,
    count(distinct case when w.asset_bucket = 'equity' and w.issuer_key like 'NAME:%'
                        then w.issuer_key end) as equity_issuers_name
from portfolio_fund p
join gold.fund_issuer_weight w on w.series_id = p.series_id and w.dataset_quarter = $quarter
group by p.ticker
