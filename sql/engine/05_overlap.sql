-- Overlap(A, B) = sum over shared equity issuers of min(weight in A, weight in B), in % of net
-- assets, for every pair of funds in the portfolio (0 when they share nothing).
with weights as (
    select p.ticker, w.issuer_key, sum(w.weight_pct) as weight_pct
    from portfolio_fund p
    join gold.fund_issuer_weight w on w.series_id = p.series_id and w.dataset_quarter = $quarter
    where w.asset_bucket = 'equity'
    group by p.ticker, w.issuer_key
),
pairs as (
    select a.ticker as fund_a, b.ticker as fund_b
    from portfolio_fund a join portfolio_fund b on a.ticker < b.ticker
),
shared as (
    select a.ticker as fund_a, b.ticker as fund_b,
           sum(least(a.weight_pct, b.weight_pct)) as overlap_pct, count(*) as shared_count
    from weights a join weights b on a.issuer_key = b.issuer_key and a.ticker < b.ticker
    group by a.ticker, b.ticker
)
select p.fund_a, p.fund_b, coalesce(s.overlap_pct, 0) as overlap_pct,
       coalesce(s.shared_count, 0) as shared_count
from pairs p
left join shared s on s.fund_a = p.fund_a and s.fund_b = p.fund_b
order by overlap_pct desc, p.fund_a, p.fund_b
