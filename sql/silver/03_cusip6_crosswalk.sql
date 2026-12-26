-- model: one row per CUSIP-6 prefix seen with a valid LEI on equity rows, and the LEI it lends.
-- Rule (Martin, 2026-12-07): lend an LEI only when the prefix has exactly one, or one LEI holds at
-- least 90 % of the prefix's rows; otherwise lei is NULL and holdings key on CUSIP6. The other
-- columns stay so the data quality report can list every prefix with several LEIs.
with pairs as (
    select substr(issuer_cusip, 1, 6) as cusip6, issuer_lei, count(*) as n
    from silver.holding
    where dataset_quarter = $quarter and asset_cat in ('EC', 'EP')
      and issuer_lei is not null and issuer_cusip is not null
    group by substr(issuer_cusip, 1, 6), issuer_lei
),
ranked as (
    select
        cusip6, issuer_lei, n,
        row_number() over (partition by cusip6 order by n desc, issuer_lei) as rk,
        count(*) over (partition by cusip6) as lei_count,
        sum(n) over (partition by cusip6) as prefix_rows
    from pairs
)
select
    cast($quarter as varchar) as dataset_quarter,
    cusip6,
    lei_count,
    prefix_rows,
    issuer_lei as top_lei,
    n as top_lei_rows,
    case when lei_count = 1 or n * 10 >= prefix_rows * 9 then issuer_lei end as lei
from ranked
where rk = 1
