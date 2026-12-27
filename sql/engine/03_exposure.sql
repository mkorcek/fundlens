-- USD exposure to each equity issuer through each fund: amount x weight / 100. One row per issuer
-- and fund, biggest issuers first, so the caller can group without re-sorting.
-- Written as amount x weight x 0.01 with amount cast to decimal(38, 2): that keeps the result an
-- exact decimal (DuckDB turns decimal / 100 into a float, and two decimal(18) operands overflow).
-- Databricks keeps 6 decimal places here (a product over 38 digits loses scale), so companies are
-- sorted by the amount in cents, as shown, then by key: both engines then give the same order.
with by_fund as (
    select
        w.issuer_key,
        w.issuer_name,
        p.ticker,
        sum(w.weight_pct) as weight_pct,
        sum(cast(p.amount_usd as decimal(38, 2)) * w.weight_pct * 0.01) as usd
    from portfolio_fund p
    join gold.fund_issuer_weight w on w.series_id = p.series_id and w.dataset_quarter = $quarter
    where w.asset_bucket = 'equity'
    group by w.issuer_key, w.issuer_name, p.ticker
)
select issuer_key, issuer_name, ticker, weight_pct, usd,
       sum(usd) over (partition by issuer_key) as issuer_usd
from by_fund
order by round(issuer_usd, 2) desc, issuer_key, usd desc, ticker
