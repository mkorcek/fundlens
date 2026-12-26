-- model: one row per issuer key, with a display name: the name the funds use most often for it
-- (ties broken alphabetically), because ISSUER_NAME varies between funds.
with names as (
    select issuer_key, issuer_name, count(*) as n
    from gold.fund_holding
    where dataset_quarter = $quarter and issuer_name is not null
    group by issuer_key, issuer_name
),
ranked as (
    select issuer_key, issuer_name,
           row_number() over (partition by issuer_key order by n desc, issuer_name) as rk
    from names
),
keys as (
    select issuer_key, count(distinct series_id) as fund_count, count(*) as holding_rows
    from gold.fund_holding
    where dataset_quarter = $quarter
    group by issuer_key
)
select
    cast($quarter as varchar) as dataset_quarter,
    k.issuer_key,
    coalesce(r.issuer_name, k.issuer_key) as issuer_name,
    case when k.issuer_key like '%:%' then null else k.issuer_key end as lei,
    k.fund_count,
    k.holding_rows
from keys k
left join ranked r on r.issuer_key = k.issuer_key and r.rk = 1
