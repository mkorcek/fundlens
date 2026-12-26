-- USD per asset bucket across the looked-through funds.
select w.asset_bucket, sum(cast(p.amount_usd as decimal(38, 2)) * w.weight_pct * 0.01) as usd
from portfolio_fund p
join gold.fund_issuer_weight w on w.series_id = p.series_id and w.dataset_quarter = $quarter
group by w.asset_bucket
