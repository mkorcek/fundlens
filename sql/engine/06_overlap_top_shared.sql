-- For each pair of funds, the 5 shared equity issuers that contribute most to their overlap.
with weights as (
    select p.ticker, w.issuer_key, w.issuer_name, sum(w.weight_pct) as weight_pct
    from portfolio_fund p
    join gold.fund_issuer_weight w on w.series_id = p.series_id and w.dataset_quarter = $quarter
    where w.asset_bucket = 'equity'
    group by p.ticker, w.issuer_key, w.issuer_name
),
ranked as (
    select a.ticker as fund_a, b.ticker as fund_b, a.issuer_key, a.issuer_name,
           a.weight_pct as weight_a, b.weight_pct as weight_b,
           row_number() over (
               partition by a.ticker, b.ticker
               order by least(a.weight_pct, b.weight_pct) desc, a.issuer_key
           ) as rk
    from weights a join weights b on a.issuer_key = b.issuer_key and a.ticker < b.ticker
)
select fund_a, fund_b, issuer_key, issuer_name, weight_a, weight_b
from ranked
where rk <= 5
order by fund_a, fund_b, rk
