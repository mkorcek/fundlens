-- Equity issuers in the portfolio keyed on CUSIP6 because their prefix carries several LEIs and
-- none holds 90 %: the same company may then appear under an LEI in another fund.
select
    w.issuer_name,
    c.cusip6,
    c.lei_count,
    c.top_lei_rows * 100.0 / c.prefix_rows as top_lei_share_pct,
    sum(cast(p.amount_usd as decimal(38, 2)) * w.weight_pct * 0.01) as usd,
    string_agg(p.ticker, ', ' order by p.ticker) as funds
from portfolio_fund p
join gold.fund_issuer_weight w on w.series_id = p.series_id and w.dataset_quarter = $quarter
join gold.cusip6_conflict c
    on w.issuer_key = 'CUSIP6:' || c.cusip6 and c.dataset_quarter = w.dataset_quarter
where w.asset_bucket = 'equity'
group by w.issuer_name, c.cusip6, c.lei_count, c.top_lei_rows, c.prefix_rows
order by usd desc
