-- title: CUSIP-6 conflicts in total
-- why: How many prefixes and rows the crosswalk decision touches.
with pairs as (
    select left(ISSUER_CUSIP, 6) as cusip6, ISSUER_LEI as lei, count(*) as n
    from bronze.FUND_REPORTED_HOLDING
    where dataset_quarter = $quarter and ASSET_CAT in ('EC', 'EP')
      and regexp_full_match(ISSUER_LEI, '[A-Z0-9]{18}[0-9]{2}') and ISSUER_LEI <> '00000000000000000000'
      and regexp_full_match(ISSUER_CUSIP, '[0-9A-Z]{9}') and ISSUER_CUSIP not in ('000000000', '999999999')
    group by cusip6, lei
),
ranked as (
    select *, row_number() over (partition by cusip6 order by n desc, lei) as rk,
              count(*) over (partition by cusip6) as leis
    from pairs
)
select count(distinct cusip6) filter (where leis > 1) as prefixes_with_several_leis,
       count(distinct cusip6) as prefixes_total,
       sum(n) filter (where leis > 1 and rk > 1) as rows_on_minority_lei,
       sum(n) as equity_rows_with_lei_and_cusip
from ranked
